# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""Pipeline files: an app's pipeline as data, ``pipelines/<app>.toml``.

::

    app = "pmu-test-streamer"
    modules = ["frame-stats", "excursion", "range-summary"]   # pswamp.modules entry points

    [[sources]]                                               # in order; the first is the default
    name = "sample"
    module = "sample-replay"                                  # a source module's entry point
    settings = { speed = "2" }                                # optional: its settings, under the environment's

    [enrich]
    cim = true                                                # the CIM graph's id and each column's Analog

``load_pipeline(path)`` (also ``Pipeline.load``) reads one into a ``Pipeline``:

- **Modules and sources are found by name**, through the ``pswamp.modules``
  entry points every module project declares; a name nothing installs is an
  error listing the names that are installed. An entry point's name is its
  module's ``name``. A source is a module too (a
  ``pswamp_core.sources.SourceModule``, which runs in its run's process, not
  in a host): ``module = "sample-replay"`` names one, instanced under the
  source's ``name``.
- **Sources stay configurable from the environment.** The set of sources is
  built on every call: ``<APP>_SOURCES`` (``name:entry-point,...``), when set,
  replaces the file's sources; ``<APP>_CIM_REFERENCE`` overrides
  ``enrich.cim_reference`` (``none`` turns enrichment off, ``enrich.cim`` included);
  and each source reads its own ``{NAME}_{SETTING}``
  block (``LIVE_PATH`` for the source named ``live``). A source's ``settings``
  table in the file gives values for those it leaves unset: written as the
  environment writes them (a list is a list or a comma separated string), and
  each must be a setting the source declares. ``<APP>`` is the app's
  name upper-cased, dashes as underscores (``PMU_TEST_STREAMER``). (The
  ``<APP>_DATA_CLIENTS`` variable of the old data clients is gone, and an
  error says so if it is still set.)
- **A source can be another pipeline's live run**: ``from = "<app>"`` and
  ``get = ["<live source>", "<module>", ...]`` instead of ``module``, found in
  ``pipelines/<app>.toml`` beside this file (``pswamp_core.relay``). In
  ``<APP>_SOURCES`` it is ``name:@<app>/<live source>+<module>``.
- **The past is named by what it holds, not by its store**: ``[past]`` gives
  the sources that hold the live source's ``records`` (alarms and the
  operators' actions), ``results`` (the modules') and ``frames``, each a
  history source of the pipeline; ``<APP>_PAST_<ROLE>`` overrides one
  (``none``: none). A recorder and a remote history are read alike.
- **Modules can be added from the environment, not removed.**
  ``<APP>_EXTRA_MODULES`` (``name,...``) appends installed modules to the
  file's: how a module developed outside the repo joins a pipeline to be tried
  in the full stack (``pswamp dev server --extra-modules``). Set it alike for the
  server and every worker that loads the file, as with ``<APP>_SOURCES``.
- **Everything ``Pipeline`` checks, plus one thing**: every class a module
  reads has a producer in the pipeline: a source's ``model`` (its primary
  output), a module's output, or the run itself (``PlayerStatus``,
  ``ErrorEvent``, ``PipelineClosed``).

``PipelineConfig`` is the file's schema. It is configuration, not a message,
so it lives here and not in ``pswamp_models``.

Run as ``python -m pswamp_core.pipeline_config modules`` or ``... validate
PATH...``: what ``uv run pswamp modules list`` and ``pswamp pipelines
validate`` call.
"""

from __future__ import annotations

import argparse
import os
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .enrich import CimReferenceEnricher
from .settings import MissingSettingError, env_key
from .sources import SourceModule, SourceSet

if TYPE_CHECKING:
    from pswamp_models.common import DataModel

    from .modules import Module
    from .pipeline import Pipeline

__all__ = [
    "MODULES_GROUP",
    "ConfiguredSources",
    "PipelineConfig",
    "PipelineConfigError",
    "available_modules",
    "extra_modules",
    "load_pipeline",
    "resolve_entry",
    "resolve_module",
]

#: The entry-point group a module project registers its module in.
MODULES_GROUP = "pswamp.modules"

_SLUG = r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$"


class PipelineConfigError(ValueError):
    """A pipeline file is unreadable, malformed, or names something unusable."""


class SourceConfig(BaseModel):
    """One source: a name, and what serves it: a source module, or another
    pipeline's live run (``from`` + ``get``, see ``pswamp_core.relay``)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$", description="The source's name: what a run switches to.")
    module: str | None = Field(
        default=None, pattern=_SLUG, description="The source module, by its pswamp.modules entry-point name."
    )
    from_app: str | None = Field(
        default=None, alias="from", pattern=_SLUG, description="Another pipeline (its app name) whose live run to relay."
    )
    get: list[str] = Field(
        default_factory=list,
        description="With `from`: that pipeline's live source, and the modules running on it, whose output to take.",
    )
    settings: dict[str, str | int | float | bool | list[str]] = Field(
        default_factory=dict,
        description="The source's settings, by lower-case name, for those {NAME}_{SETTING} leaves unset.",
    )

    @model_validator(mode="after")
    def _one_way_to_be_served(self) -> SourceConfig:
        if (self.module is None) == (self.from_app is None):
            raise ValueError("set `module` (a source module) or `from` (another pipeline), one of them")
        if (self.from_app is None) == bool(self.get):
            raise ValueError("`get` goes with `from`, and `from` needs it")
        if self.settings and self.from_app is not None:
            raise ValueError("a relay has no settings")
        return self

    def setting_values(self) -> tuple[tuple[str, str], ...]:
        """``settings`` as the environment would write them: strings, a list comma separated."""
        def text(value: object) -> str:
            if isinstance(value, list):
                return ",".join(value)
            return str(value).lower() if isinstance(value, bool) else str(value)

        return tuple((key.lower(), text(value)) for key, value in self.settings.items())

    @property
    def spec(self) -> str:
        """The entry point, as ``<APP>_SOURCES`` writes it: ``@pipeline/get1+get2`` for a relay."""
        return self.module or f"@{self.from_app}/{'+'.join(self.get)}"


class EnrichConfig(BaseModel):
    """What every record from the sources gets on its way to the pipeline."""

    model_config = ConfigDict(extra="forbid")

    cim: bool = Field(
        default=False,
        description="Tie every PMU frame to the CIM graph: its model id, and each column's Analog (pswamp_core.cim).",
    )
    cim_reference: str | None = Field(
        default=None, description='A fixed CIM reference id, when not cim; "none" or absent: no reference.'
    )


#: What a pipeline's past is made of, each held by one of its history sources (``[past]``).
PAST_ROLES = ("records", "results", "frames")


class PastConfig(BaseModel):
    """Which of the pipeline's sources hold its live source's past (ADR-019), by what they hold.

    A source, not a store: a recorder (DuckDB) and a remote history (ClickHouse, behind the remote
    data contract) are read alike, so a deployment chooses which holds the frames without a change
    of code. ``<APP>_PAST_<ROLE>`` (``GRID_MONITOR_PAST_FRAMES=remote``) overrides each, ``none``
    for none. Unset, that part of the past is not there, and a read of it says so."""

    model_config = ConfigDict(extra="forbid")

    records: str | None = Field(default=None, description="The source of the alarms and the operators' actions on them.")
    results: str | None = Field(default=None, description="The source of the modules' results.")
    frames: str | None = Field(default=None, description="The source of the live source's frames.")


class PipelineConfig(BaseModel):
    """The schema of ``pipelines/<app>.toml``."""

    model_config = ConfigDict(extra="forbid")

    app: str = Field(pattern=_SLUG, description="The app's name: its topics' namespace and its variables' prefix.")
    modules: list[str] = Field(default_factory=list, description="Module entry-point names.")
    sources: list[SourceConfig] = Field(min_length=1, description="The sources, the default first.")
    enrich: EnrichConfig = Field(default_factory=EnrichConfig)
    past: PastConfig = Field(default_factory=PastConfig)

    @model_validator(mode="after")
    def _unique(self) -> PipelineConfig:
        for what, names in (("module", self.modules), ("source", [s.name for s in self.sources])):
            twice = sorted({name for name in names if names.count(name) > 1})
            if twice:
                raise ValueError(f"{what} {', '.join(twice)} listed twice")
        return self

    def build(self, folder: Path | None = None) -> Pipeline:
        """The ``Pipeline`` this declares: modules resolved, every check run.
        ``folder`` is where the other pipelines' files are, for a relay."""
        from .pipeline import Pipeline

        installed = available_modules()
        names = [*self.modules, *extra_modules(self.app, self.modules)]
        modules = tuple(resolve_module(name, installed) for name in names)
        sources = ConfiguredSources(
            app=self.app,
            default_sources=",".join(f"{s.name}:{s.spec}" for s in self.sources),
            folder=folder,
            cim_reference=self.enrich.cim_reference,
            cim=self.enrich.cim,
            settings=tuple((s.name, s.setting_values()) for s in self.sources if s.settings),
            past=tuple((role, name) for role, name in self.past.model_dump().items() if name),
        )
        sources.check_settings()
        sources.check_past()
        return Pipeline(self.app, sources, modules=modules, source_models=sources.source_models())


def extra_modules(app: str, listed: Sequence[str] = ()) -> list[str]:
    """The modules ``<APP>_EXTRA_MODULES`` adds to the app's pipeline file (``listed``: the file's).

    Raises ``PipelineConfigError`` for a name given twice or already in the file: the variable only
    adds, so a doubled name is a mistake rather than something to merge."""
    variable = env_key(app, "EXTRA_MODULES")
    names = [name for name in (item.strip() for item in os.environ.get(variable, "").split(",")) if name]
    twice = sorted({name for name in names if name in listed or names.count(name) > 1})
    if twice:
        raise PipelineConfigError(f"{variable}: {', '.join(twice)} listed twice (or already in the pipeline file)")
    return names


@dataclass(frozen=True)
class ConfiguredSources:
    """A pipeline file's ``SourceSet`` factory. Reads the environment on every
    call, so a deployment's ``<APP>_SOURCES`` and ``{NAME}_{SETTING}`` apply."""

    app: str
    #: The file's sources, as an ``<APP>_SOURCES`` value.
    default_sources: str
    #: Where the other pipelines' files are, for a source that relays one.
    folder: Path | None = None
    cim_reference: str | None = None
    cim: bool = False
    #: The file's ``settings`` per source name: ``(name, ((keyword, value), ...))``.
    settings: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = ()
    #: The file's ``[past]``: ``(role, source name)`` per role it names.
    past: tuple[tuple[str, str], ...] = ()

    def past_variable(self, role: str) -> str:
        return env_key(self.app, f"PAST_{role}")

    def past_source(self, role: str) -> str | None:
        """The name of the source holding ``role`` of the past (``PAST_ROLES``): the environment's
        ``<APP>_PAST_<ROLE>`` if set (``none``: none), else the file's ``[past]``; ``None`` for none."""
        if role not in PAST_ROLES:
            raise ValueError(f"{role!r} is not a part of the past; the parts are {', '.join(PAST_ROLES)}")
        name = os.environ.get(self.past_variable(role), "").strip() or dict(self.past).get(role)
        return None if not name or name == "none" else name

    def check_past(self) -> None:
        """Every part of the past is held by a history source of the pipeline. A source the file names
        that ``<APP>_SOURCES`` dropped is no error (that part of the past is then not there, as dropping
        ``records`` drops the alarms' history); one the file's sources do not have, or the environment
        names and the sources do not have, is."""
        classes = dict(self.source_classes())
        own = {entry.partition(":")[0] for entry in self.default_sources.split(",")}
        for role in PAST_ROLES:
            name = self.past_source(role)
            if name is None:
                continue
            cls = classes.get(name)
            named_here = not os.environ.get(self.past_variable(role), "").strip()
            where = f"{self.past_variable(role)} or [past] {role}"
            if cls is None and named_here and name in own:
                continue  # <APP>_SOURCES replaced it
            if cls is None:
                raise PipelineConfigError(
                    f"{self.app}: its past's {role} is {name!r} ({where}), which is none of its sources: {', '.join(classes)}"
                )
            if cls.kind != "history":
                raise PipelineConfigError(f"{self.app}: its past's {role} is {name!r} ({where}), which is {cls.kind}, not a history")
            if role != "frames" and not callable(getattr(cls, "read_messages", None)):
                raise PipelineConfigError(
                    f"{self.app}: its past's {role} is {name!r} ({where}), which cannot read messages back (a recorder can)"
                )

    def settings_of(self, name: str) -> dict[str, str]:
        return dict(next((values for source, values in self.settings if source == name), ()))

    def check_settings(self) -> None:
        """Every setting the file gives a source is one that source declares."""
        classes = dict(self.source_classes())
        for name, values in self.settings:
            cls = classes.get(name)
            if cls is None:
                continue  # <APP>_SOURCES replaced it
            known = {setting.setting.lower() for setting in cls.env_settings}
            unknown = sorted(key for key, _ in values if key not in known)
            if unknown:
                raise PipelineConfigError(
                    f"{self.app}: source {name!r} has no setting {', '.join(unknown)}; it has {', '.join(sorted(known)) or 'none'}"
                )

    def build_past(self, role: str) -> SourceModule | None:
        """The source holding ``role`` of the past, built alone as a reader (``build``); ``None`` when
        the pipeline names none, or names one it does not have (``check_past`` refused that at load)."""
        name = self.past_source(role)
        if name is None:
            return None
        try:
            return self.build(name)
        except KeyError:
            return None

    def build(self, name: str) -> SourceModule:
        """The source called ``name`` alone, as the next ``SourceSet`` would build it: for a reader
        that is not a run (the server reading a recorder). Raises ``KeyError`` for no such source."""
        cls = dict(self.source_classes())[name]
        return cls.from_env(name, defaults=self.settings_of(name))

    @property
    def sources_variable(self) -> str:
        return env_key(self.app, "SOURCES")

    @property
    def cim_variable(self) -> str:
        return env_key(self.app, "CIM_REFERENCE")

    def source_specs(self) -> list[tuple[str, str]]:
        """``(name, entry point)`` per source, the environment's if set.

        Raises ``PipelineConfigError`` when the retired ``<APP>_DATA_CLIENTS``
        is still set, or a value is not ``name:entry-point``."""
        legacy = env_key(self.app, "DATA_CLIENTS")
        if os.environ.get(legacy, "").strip():
            raise PipelineConfigError(
                f"{legacy} is no longer read: sources are modules now. "
                f"Set {self.sources_variable}=name:entry-point,... instead, e.g. "
                f"{self.sources_variable}=sample:sample-replay,live:live-synthetic "
                "(the entry-point names are listed by `uv run pswamp modules list`)"
            )
        spec = os.environ.get(self.sources_variable, "").strip() or self.default_sources
        specs = []
        for entry in (item.strip() for item in spec.split(",")):
            if not entry:
                continue
            name, _, module = entry.partition(":")
            if not name or not module or ":" in module:
                raise PipelineConfigError(f"{self.sources_variable}: {entry!r} is not name:entry-point")
            specs.append((name, module))
        if not specs:
            raise PipelineConfigError(f"{self.sources_variable} names nothing")
        return specs

    def source_classes(self) -> list[tuple[str, type[SourceModule]]]:
        """``(name, class)`` per source, the classes resolved through the entry points."""
        installed = available_modules()
        classes = []
        for name, module in self.source_specs():
            if module.startswith("@"):  # another pipeline's live run: @pipeline/get1+get2
                from .relay import relay_for

                owner, _, get = module[1:].partition("/")
                classes.append((name, relay_for(self.folder, owner, [item for item in get.split("+") if item])))
                continue
            cls = resolve_entry(module, installed)
            if not issubclass(cls, SourceModule):
                raise PipelineConfigError(f"{self.sources_variable}: {module!r} is an analysis module, not a source")
            classes.append((name, cls))
        return classes

    def source_models(self) -> tuple[type[DataModel], ...]:
        """What the sources serve (every class of their ``outputs``), without building one."""
        return tuple(dict.fromkeys(model for _, cls in self.source_classes() for model in cls.outputs))

    def __call__(self) -> SourceSet:
        override = os.environ.get(self.cim_variable, "").strip()
        reference = override or self.cim_reference
        if override == "none" or reference is None and not self.cim:
            enrichers = []
        elif self.cim and not override:
            from .cim.enrich import CimEnricher  # the [cim] extra

            enrichers = [CimEnricher()]
        else:
            enrichers = [] if reference == "none" else [CimReferenceEnricher(reference)]
        return SourceSet(
            [cls.from_env(name, defaults=self.settings_of(name)) for name, cls in self.source_classes()], enrichers=enrichers
        )


def available_modules() -> dict[str, EntryPoint]:
    """Every installed module, by entry-point name."""
    return {point.name: point for point in entry_points(group=MODULES_GROUP)}


def resolve_entry(name: str, installed: dict[str, EntryPoint] | None = None) -> type[Module]:
    """The class registered as ``name``: an analysis module or a source."""
    from .modules import Module

    installed = available_modules() if installed is None else installed
    point = installed.get(name)
    if point is None:
        known = ", ".join(sorted(installed)) or "none"
        raise PipelineConfigError(
            f"no module named {name!r} is installed (entry-point group {MODULES_GROUP}); installed: {known}"
        )
    try:
        cls = point.load()
    except Exception as error:  # an import error in the module's own code
        raise PipelineConfigError(f"module {name!r} ({point.value}) does not import: {error}") from error
    if not (isinstance(cls, type) and issubclass(cls, Module)):
        raise PipelineConfigError(f"module {name!r} ({point.value}) is not a Module (an analysis module or a source)")
    if cls.name != name:
        raise PipelineConfigError(f"module {name!r} ({point.value}) is named {cls.name!r}; the two must match")
    return cls


def resolve_module(name: str, installed: dict[str, EntryPoint] | None = None) -> type[Module]:
    """The analysis module class registered as ``name``."""
    cls = resolve_entry(name, installed)
    if issubclass(cls, SourceModule):
        raise PipelineConfigError(f"{name!r} is a source ({cls.kind}), not an analysis module")
    return cls


def load_pipeline(path: str | os.PathLike[str]) -> Pipeline:
    """Read and check the pipeline file at ``path``. Raises
    ``PipelineConfigError``, saying which file and why."""
    path = Path(path)
    try:
        # utf-8-sig: a BOM (as some Windows editors write) is not a TOML error.
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise PipelineConfigError(f"{path}: no such pipeline file (relative paths are from {Path.cwd()})") from None
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise PipelineConfigError(f"{path}: {error}") from error
    try:
        return PipelineConfig.model_validate(data).build(path.parent)
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in e['loc']) or '(file)'}: {e['msg']}" for e in error.errors()
        )
        raise PipelineConfigError(f"{path}: {problems}") from None
    except (ValueError, MissingSettingError) as error:
        raise PipelineConfigError(f"{path}: {error}") from error


# --- what `pswamp modules list` and `pswamp pipelines validate` run --------------------


def _names(models: Sequence[type]) -> str:
    return ", ".join(model.__name__ for model in models) or "-"


def _list_modules() -> int:
    installed = available_modules()
    if not installed:
        print(f"No module is installed (entry-point group {MODULES_GROUP}).")
        return 0
    failed = 0
    for name, point in sorted(installed.items()):
        distribution = point.dist.name if point.dist is not None else "?"
        print(f"{name}  ({distribution}, {point.value})")
        try:
            cls = resolve_entry(name, installed)
        except PipelineConfigError as error:
            print(f"    error:    {error}")
            failed += 1
            continue
        if issubclass(cls, SourceModule):
            playable = "playable" if cls.commands else "not playable"
            print(f"    kind:     source ({cls.kind}, {playable})")
            print("    reads:    -")
        else:
            print("    kind:     module")
            print(f"    reads:    {_names(cls.input_models())}")
        print(f"    emits:    {_names(cls.outputs)}")
        print(f"    commands: {_names(cls.commands)}")
    return 1 if failed else 0


def _validate(paths: Sequence[str]) -> int:
    failed = 0
    for name in paths:
        try:
            pipeline = load_pipeline(name)
        except PipelineConfigError as error:
            print(f"FAIL  {error}")
            failed += 1
            continue
        sources = [source for source, _ in pipeline.sources.source_specs()]  # type: ignore[attr-defined]
        modules = ", ".join(m.name for m in pipeline.modules) or "none"
        print(f"ok    {name}: app {pipeline.app}, sources {', '.join(sources)}, modules {modules}")
    return 1 if failed else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m pswamp_core.pipeline_config")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("modules", help="list the installed modules")
    validate = commands.add_parser("validate", help="load and check pipeline files")
    validate.add_argument("paths", nargs="+")
    args = parser.parse_args(argv)
    return _list_modules() if args.command == "modules" else _validate(args.paths)


if __name__ == "__main__":
    sys.exit(main())
