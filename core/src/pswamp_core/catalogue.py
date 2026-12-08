# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""The Kafka topic catalogue: every topic of every pipeline, generated from the code.

What p-SWAMP puts on a broker is decided by the code: a topic is
``<app>.<message topic>`` (``Transport.topic``), its record key the run's
(``pswamp_core.keys``), its value the message's JSON (``KafkaTransport``), and
who publishes and who reads it follows from each pipeline file and each
module's ``inputs``, ``outputs`` and ``commands``. ``build_catalogue`` reads
all of that and says it as one JSON document, for someone who wants to consume
those topics without reading the code: a tool in another language, an agent,
the documentation site.

    python -m pswamp_core.catalogue dump doc/kafka/catalogue.json [--pipelines pipelines]

``pswamp api generate`` runs that and commits the file; ``pswamp check`` fails
while it is stale. The document holds:

- ``transport``: the naming, the record's key and value, and the topics' configuration.
- ``keys``: what a record key says, and how to follow one run.
- ``apps``: per pipeline, its sources, its modules and every topic it uses,
  with the message on it, who produces it and who consumes it.
- ``messages``: per message class, its topic, version, description and
  examples, and its JSON Schema (2020-12) under ``$defs``.

It is deterministic (no time, no environment), so a stale copy shows up as a
diff. ``<APP>_SOURCES`` and ``<APP>_EXTRA_MODULES`` are ignored: the catalogue
is what the pipeline files declare, not what one deployment adds.
"""

from __future__ import annotations

import argparse
import inspect
import json
import os
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pswamp_models.common import ACTS_ON, Command, DataModel, ErrorEvent, ModuleStarted, PipelineClosed
from pswamp_models.common.examples import MissingExample, example_of
from pswamp_models.player import PlayerStatus
from pydantic.json_schema import models_json_schema

from .pipeline_config import MODULES_GROUP, available_modules, load_pipeline
from .settings import env_key
from .transport.kafka import LIVE_TOPIC_CONFIGS

if TYPE_CHECKING:
    from .pipeline import Pipeline

__all__ = ["CATALOGUE_VERSION", "CatalogueError", "build_catalogue", "dumps", "examples_of"]

#: Bumped by hand when the document's own shape changes, not when a topic does.
CATALOGUE_VERSION = "1"

ROLE_DATA, ROLE_RESULT, ROLE_COMMAND, ROLE_CONTROL = "data", "result", "command", "control"

#: What the server's run (behind the web API) is called as a producer or a consumer.
THE_RUN = "the run (web API)"
THE_HOSTS = "every module host"


class CatalogueError(ValueError):
    """The catalogue cannot be built as the code stands: a message has no example, or two
    message classes share a name."""


def examples_of(cls: type[DataModel]) -> list[dict[str, Any]]:
    """``cls``'s examples: the one assembled from its fields' (``pswamp_models.common.example_of``).

    Raises:
        MissingExample: a field of ``cls`` has no example, which the error names.
    """
    return [example_of(cls)]


@dataclass
class _Topic:
    model: type[DataModel]
    role: str
    on_kafka: str
    producers: set[str] = field(default_factory=set)
    consumers: set[str] = field(default_factory=set)


def _role(model: type[DataModel], results: Iterable[type[DataModel]]) -> str:
    if issubclass(model, Command):
        return ROLE_COMMAND
    if model in (ErrorEvent, PipelineClosed, ModuleStarted, PlayerStatus):
        return ROLE_CONTROL
    return ROLE_RESULT if model in results else ROLE_DATA


def _topics(pipeline: Pipeline) -> dict[type[DataModel], _Topic]:
    """Every class the pipeline puts on its transport, with its producers and consumers."""
    topics: dict[type[DataModel], _Topic] = {}
    results = pipeline.results

    def topic(model: type[DataModel], on_kafka: str) -> _Topic:
        entry = topics.get(model)
        if entry is None:
            entry = topics[model] = _Topic(model, _role(model, results), on_kafka)
        return entry

    # What the sources serve. A live source's shared run publishes everything it serves; any
    # run publishes a frame a module reads; what a history serves otherwise stays in its run.
    sources = pipeline.sources.source_classes()  # type: ignore[attr-defined]
    live_served: set[type[DataModel]] = set()
    for name, source in sources:
        relayed = getattr(source, "owner", "")
        label = f"source {name}" + (f" (relayed from {relayed}, key live.{source.owner_source})" if relayed else "")
        for model in source.outputs:
            if source.kind == "live":
                live_served.add(model)
            elif model not in pipeline.inputs:
                continue
            topic(model, "").producers.add(label)
    for model, entry in topics.items():
        if model in live_served and model in pipeline.inputs:
            entry.on_kafka = "from the live sources' shared runs (key live.<source>), and from every run, as its modules read it"
        elif model in live_served:
            entry.on_kafka = "from the live sources' shared runs (key live.<source>)"
        else:
            entry.on_kafka = "from every run, as its modules read it"

    for module in pipeline.modules:
        for model in module.outputs:
            topic(model, "always").producers.add(module.name)
    for module in pipeline.modules:
        for model in module.input_models():
            topic(model, "always").consumers.add(module.name)

    for model in results:
        topic(model, "always").consumers.add(THE_RUN)

    for command, receiver in pipeline.command_receivers.items():
        entry = topic(command, "always")
        entry.producers.add("the web API")
        if receiver == "the player":
            entry.consumers.add(f"{THE_RUN}: its player")
        elif receiver.startswith("source "):
            entry.consumers.add(f"{THE_RUN}: {receiver}, on its shared run (key live.{receiver.removeprefix('source ')})")
        else:
            module = next(m for m in pipeline.modules if m.__name__ == receiver)
            entry.consumers.add(module.name)
    for module in pipeline.modules:
        for model in module.outputs:
            if issubclass(model, Command):
                topics[model].producers.add(module.name)

    if live_served or PlayerStatus in topics:
        status = topic(PlayerStatus, "")
        where = ["from the live sources' shared runs"] if live_served else []
        if PlayerStatus in pipeline.inputs:
            where.append("from every run, as its modules read it")
        status.on_kafka = ", and ".join(where)
        status.producers.add(THE_RUN)
        if live_served:
            status.consumers.add(f"{THE_RUN}: the runs following a live source")

    errors = topic(ErrorEvent, "always")
    errors.producers.update({THE_RUN, THE_HOSTS})
    errors.consumers.add(f"{THE_RUN}: the error tray")
    if pipeline.modules:
        closed = topic(PipelineClosed, "always")
        closed.producers.add(THE_RUN)
        closed.consumers.add(THE_HOSTS)
        started = topic(ModuleStarted, "always")
        started.producers.add(THE_HOSTS)
        if any(command.sticky for module in pipeline.modules for command in module.commands):
            started.consumers.add(f"{THE_RUN}: sends the module's settings again")
    return topics


def _first_paragraph(text: str | None) -> str:
    return inspect.cleandoc(text).split("\n\n")[0].replace("\n", " ") if text else ""


def _description(model: type[DataModel]) -> str:
    """The class's own docstring, else its module's first paragraph (a result envelope
    usually documents itself there: ``FrameStatsResult (topic frame.stats.result): ...``)."""
    own = model.__dict__.get("__doc__")
    if own:
        return inspect.cleandoc(own)
    return _first_paragraph(sys.modules[model.__module__].__doc__)


def _package(model: type[DataModel]) -> str:
    parts = model.__module__.split(".")
    return ".".join(parts[:2]) if parts[0] == "pswamp_models" else model.__module__


def _module_entry(module: type, distributions: dict[str, str]) -> dict[str, Any]:
    names = lambda models: [m.__name__ for m in models]  # noqa: E731
    return {
        "name": module.name,
        "distribution": distributions.get(module.name),
        "description": _first_paragraph(module.__doc__),
        "reads": names(module.input_models()),
        "emits": names(m for m in module.outputs if not issubclass(m, Command)),
        "sends": names(m for m in module.outputs if issubclass(m, Command)),
        "accepts": names(module.commands),
    }


def _source_entry(name: str, source: type, distributions: dict[str, str]) -> dict[str, Any]:
    relayed = getattr(source, "owner", "")
    return {
        "name": name,
        "module": None if relayed else source.name,
        "relays": f"{relayed}/{source.owner_source}" if relayed else None,
        "distribution": None if relayed else distributions.get(source.name),
        "kind": source.kind,
        "description": _first_paragraph(source.__doc__),
        "emits": [m.__name__ for m in source.outputs],
        "accepts": [m.__name__ for m in source.commands],
    }


def _without_environment(apps: Iterable[str]) -> dict[str, str]:
    """Drop what a deployment adds to the pipeline files, and return it, to put back."""
    removed = {}
    for app in apps:
        for setting in ("SOURCES", "EXTRA_MODULES", "CIM_REFERENCE"):
            name = env_key(app, setting)
            if name in os.environ:
                removed[name] = os.environ.pop(name)
    return removed


def _app_names(files: Sequence[Path]) -> list[str]:
    import tomllib

    names = []
    for path in files:
        app = tomllib.loads(path.read_text(encoding="utf-8-sig")).get("app")
        if isinstance(app, str):
            names.append(app)
    return names


def build_catalogue(pipelines_dir: str | os.PathLike[str]) -> dict[str, Any]:
    """The catalogue of every ``*.toml`` pipeline file in ``pipelines_dir``.

    Raises ``CatalogueError`` for a message with no example or two message classes of
    one name, and ``PipelineConfigError`` for a pipeline file that does not load.
    """
    files = sorted(Path(pipelines_dir).glob("*.toml"))
    # A pipeline's sources read the environment on every call, so it stays out until the end.
    removed = _without_environment(_app_names(files))
    try:
        return _build(files)
    finally:
        os.environ.update(removed)


def _build(files: Sequence[Path]) -> dict[str, Any]:
    pipelines = [load_pipeline(path) for path in files]
    apps = {pipeline.app: (path, pipeline, _topics(pipeline)) for path, pipeline in zip(files, pipelines, strict=True)}
    distributions = {
        name: point.dist.name for name, point in available_modules().items() if point.dist is not None
    }
    by_name: dict[str, type[DataModel]] = {}
    for _, _, topics in apps.values():
        for model in topics:
            other = by_name.setdefault(model.__name__, model)
            if other is not model:
                raise CatalogueError(
                    f"two message classes are named {model.__name__}: {other.__module__} and {model.__module__}; "
                    "the catalogue names a message by its class"
                )
    missing = []
    for name in sorted(by_name):
        try:
            examples_of(by_name[name])
        except MissingExample as error:
            missing.append(f"{name} ({error})")
    if missing:
        raise CatalogueError(f"no example for {'; '.join(missing)}")
    unsaid = sorted(
        name for name, model in by_name.items() if issubclass(model, Command) and model.acts_on not in ACTS_ON
    )
    if unsaid:
        raise CatalogueError(
            f"{', '.join(unsaid)} does not say what it acts on: set acts_on to one of {', '.join(ACTS_ON)} "
            "(see models/tests/test_models_commands.py)"
        )

    ordered = [by_name[name] for name in sorted(by_name)]
    refs, schema = models_json_schema(
        [(model, "serialization") for model in ordered], ref_template="#/$defs/{model}"
    )
    messages = {
        model.__name__: {
            "topic": model.topic,
            "version": _version(model),
            "package": _package(model),
            "description": _description(model),
            **({"acts_on": model.acts_on} if issubclass(model, Command) else {}),
            "schema": refs[(model, "serialization")],
            "examples": examples_of(model),
        }
        for model in ordered
    }

    catalogue_apps = {}
    for app, (path, pipeline, topics) in sorted(apps.items()):
        catalogue_apps[app] = {
            "pipeline": f"pipelines/{path.name}",
            "sources": [
                _source_entry(name, cls, distributions)
                for name, cls in pipeline.sources.source_classes()  # type: ignore[attr-defined]
            ],
            "modules": [_module_entry(module, distributions) for module in pipeline.modules],
            "topics": sorted(
                (
                    {
                        "topic": f"{app}.{entry.model.topic}",
                        "message": entry.model.__name__,
                        "role": entry.role,
                        **({"acts_on": entry.model.acts_on} if issubclass(entry.model, Command) else {}),
                        "producers": sorted(entry.producers),
                        "consumers": sorted(entry.consumers),
                        "on_kafka": entry.on_kafka,
                    }
                    for entry in topics.values()
                ),
                key=lambda entry: entry["topic"],
            ),
        }

    return {
        "catalogue_version": CATALOGUE_VERSION,
        "description": (
            "Every Kafka topic p-SWAMP's pipelines use, generated from the code by "
            "`python -m pswamp_core.catalogue dump` (`uv run pswamp api generate`). Do not edit by hand."
        ),
        "notes": {
            "producers_and_consumers": "what each pipeline file declares, its modules, its sources and the run "
            "behind the web API. The web backend's pages also read a live run's topics outside the pipeline (the "
            "grid page reads cim.edits, sim.event and scada.scan), and anyone may subscribe to any topic: a topic "
            "with no consumer listed is read outside the pipeline",
            "roles": "data: what a source serves; result: what a module publishes; command: an action, addressed "
            "by its class to its one receiver; control: the runs' and module hosts' own bookkeeping",
            "acts_on": "every command says what it acts on (its acts_on): only a 'grid' command is something an "
            "operator does to a real grid; a 'simulation' command exists to stage a scenario in the live "
            "simulation (a trip, a short circuit) and has no real-world counterpart",
        },
        "acts_on": dict(ACTS_ON),
        "transport": _transport(),
        "keys": _keys(),
        "apps": catalogue_apps,
        "messages": messages,
        "$defs": schema.get("$defs", {}),
    }


def _version(model: type[DataModel]) -> str | None:
    default = model.model_fields["version"].default
    return default if isinstance(default, str) else None


def _transport() -> dict[str, Any]:
    return {
        "enabled_by": "PSWAMP_TRANSPORT=kafka:pswamp_core.transport.kafka:KafkaTransport and KAFKA_BOOTSTRAP_SERVERS; "
        "without them every message stays in the server's process and nothing reaches a broker",
        "topic": "<app>.<message topic>: the app is the pipeline's name, the message topic its class name dotted "
        "(PmuFrame -> pmu.frame)",
        "record_key": "the run's key, UTF-8 (see keys)",
        "record_value": "the message as UTF-8 JSON, the pydantic serialisation of its class; NaN is null. "
        "A consumer validates it against the message's schema; p-SWAMP drops a record that does not validate",
        "record_headers": "none; the record's CreateTime is when it was sent",
        "partitions": 1,
        "replication_factor": "KAFKA_REPLICATION_FACTOR, 1 by default",
        "topic_config": dict(LIVE_TOPIC_CONFIGS),
        "retention": "about a minute: a topic is a live hop, not a store. Read it as it happens; nothing older is kept",
        "topic_creation": "p-SWAMP creates each topic on first use; the brokers it deploys have auto-create off",
        "consumer": "p-SWAMP reads with no consumer group and commits no offset, from each topic's end. "
        "An outside consumer should do the same, or use a group of its own: it never affects p-SWAMP",
        "versioning": "every message carries its schema version (the `version` field, pinned per class); "
        "a breaking change to a message bumps it, and the old version fails validation",
    }


def _keys() -> dict[str, Any]:
    return {
        "format": "<run>[#<run id>.<stream>]",
        "run": "what the run is isolated by: a client id (a browser's run of a recording), or live.<source> "
        "(the one shared run of a live source, every viewer's)",
        "run_id": "milliseconds since the epoch when the run started, increasing: a new run of the same client "
        "has a larger one",
        "stream": "counts the times the run's stream started over (a seek, a source switch, a loop); "
        "a consumer resets what it derived when it goes up",
        "follow_one_run": "keep the records whose key is <run> or starts with <run>#",
        "commands": "a command to a live source is keyed live.<source>; any other command carries the key of "
        "the run it is for",
        "examples": ["live.rtsim#1773480413580.0", "4812937#1773480420001.2", "live.rtsim"],
    }


def dumps(catalogue: dict[str, Any]) -> str:
    """The committed form: two-space indent, LF, a final newline. Keys keep the order they were
    built in, which is deterministic (apps and messages sorted, a schema's fields and an example's
    keys in the model's order), so a reader sees a message's fields as its class declares them."""
    return json.dumps(catalogue, indent=2, ensure_ascii=False) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m pswamp_core.catalogue")
    commands = parser.add_subparsers(dest="command", required=True)
    dump = commands.add_parser("dump", help="write the Kafka topic catalogue")
    dump.add_argument("out", help="the file to write ('-' for stdout)")
    dump.add_argument("--pipelines", default="pipelines", help="the folder of pipeline files (default: pipelines)")
    args = parser.parse_args(argv)
    if not available_modules():
        print(f"no module is installed (entry-point group {MODULES_GROUP})", file=sys.stderr)
        return 1
    text = dumps(build_catalogue(args.pipelines))
    if args.out == "-":
        sys.stdout.write(text)
    else:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
