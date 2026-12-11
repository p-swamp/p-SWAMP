"""Generate the site's pages that are not files under doc/ (run by mkdocs-gen-files).

* the READMEs in ``layout.COLLECTED_READMES`` (the CLI, the module projects,
  the k8s manifests), each published with "Edit this page" pointing at its source;
* the nav of ``doc/adr/`` (``adr/SUMMARY.md``, read by literate-nav), so the
  ADRs list in order and the template stays off the site;
* the Contributors page, read from GitHub at build time (``contributors.py``);
* one section per module (``modules/<name>/``): its README, the pages and files
  of its own ``docs/`` folder if it has one, and its API reference, generated
  from its docstrings and those of its messages. A new module is on the site
  with no edit here, once ``doc/modules/index.md`` says what it is for (a
  module that it does not link is a warning, so ``--strict`` fails on it).

Pages are written verbatim: their relative links are fixed at build time by
``hooks.py``, against ``layout.py``'s table of where each page comes from.
"""

from __future__ import annotations

import html
import json
import logging
import re
import sys
import tomllib
from pathlib import Path

import mkdocs_gen_files

sys.path.insert(0, str(Path(__file__).parent))

import contributors  # noqa: E402  (found through the line above)
import layout  # noqa: E402

# A logger under "mkdocs.", so a warning counts for --strict.
log = logging.getLogger("mkdocs.plugins.pswamp_docs")


def read(repo_path: str) -> str:
    return (layout.REPO / repo_path).read_text(encoding="utf-8")


def publish(uri: str, repo_path: str) -> None:
    """Publish ``repo_path`` as the page ``uri``, editable at its source."""
    with mkdocs_gen_files.open(uri, "w", encoding="utf-8") as page:
        page.write(read(repo_path))
    mkdocs_gen_files.set_edit_path(uri, layout.edit_path(repo_path))


def title(repo_path: str) -> str:
    """A page's first heading, without an ``ADR-NNN:`` prefix."""
    match = re.search(r"^# (.+)$", read(repo_path), re.MULTILINE)
    text = match.group(1).strip() if match else Path(repo_path).stem
    return re.sub(r"^ADR-\d+:\s*", "", text)


def adr_nav() -> None:
    adrs = sorted(p.name for p in (layout.REPO / layout.DOCS_DIR / "adr").glob("[0-9][0-9][0-9]-*.md"))
    lines = ["* [Overview](README.md)"]
    lines += [f"* [{name[:3]} · {title(f'{layout.DOCS_DIR}/adr/{name}')}]({name})" for name in adrs]
    with mkdocs_gen_files.open("adr/SUMMARY.md", "w", encoding="utf-8") as nav:
        nav.write("\n".join(lines) + "\n")


def manifest(name: str) -> dict:
    return tomllib.loads(read(f"modules/{name}/pyproject.toml"))


def api_page(name: str) -> str:
    """The module's API reference: its package's docstrings, then its messages'."""
    project = manifest(name)
    package = project["tool"]["uv"]["build-backend"]["module-name"]  # pswamp_modules.<pkg>
    entry_points = project["project"].get("entry-points", {}).get("pswamp.modules", {})
    lines = [f"# {name}: API reference", ""]
    lines += [
        f"Generated from the docstrings of `{project['project']['name']}`. What the module reads, "
        "emits and accepts, and how to run it, is on its [overview](index.md).",
        "",
    ]
    for entry, target in entry_points.items():
        lines.append(f"Entry point `{entry}` (group `pswamp.modules`): `{target}`.")
        lines.append("")
    # A module's process() and its inputs/outputs rarely carry a docstring, and
    # they are the point of the page: show members whether documented or not.
    shown = ["    options:", "      show_if_no_docstring: true"]
    lines += [f"## `{package}`", "", f"::: {package}", *shown, ""]
    models = package.replace("pswamp_modules.", "pswamp_models.", 1)
    models_dir = layout.REPO / "models" / "src" / Path(*models.split("."))
    if models_dir.is_dir() or models_dir.with_suffix(".py").is_file():
        lines += [
            "## Its messages",
            "",
            "A module's messages live in `pswamp-models`, never in the module, so that anything "
            "can read them without importing the module.",
            "",
            f"::: {models}",
            *shown,
            "",
        ]
    return "\n".join(lines)


def module_nav_entries(name: str) -> list[str]:
    """The module's own pages, relative to its section, in nav order (excluding overview and API)."""
    pages = [rel for rel in layout.module_doc_files(name) if rel.endswith(".md")]
    for reserved in layout.RESERVED_MODULE_PAGES:
        if reserved in pages:
            log.warning(f"modules/{name}/docs/{reserved}: the name is taken by a generated page; rename it")
    summary = layout.REPO / "modules" / name / "docs" / "SUMMARY.md"
    if summary.is_file():
        return [line.rstrip() for line in summary.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [
        f"* [{title(f'modules/{name}/docs/{rel}')}]({rel})"
        for rel in pages
        if rel not in layout.RESERVED_MODULE_PAGES and rel != "SUMMARY.md"
    ]


def module_section(name: str) -> None:
    publish(f"modules/{name}/index.md", f"modules/{name}/README.md")
    for rel in layout.module_doc_files(name):
        if rel in layout.RESERVED_MODULE_PAGES or rel == "SUMMARY.md":
            continue
        source = layout.REPO / "modules" / name / "docs" / rel
        uri = f"modules/{name}/{rel}"
        if rel.endswith(".md"):
            publish(uri, f"modules/{name}/docs/{rel}")
        else:
            with mkdocs_gen_files.open(uri, "wb") as out:
                out.write(source.read_bytes())
    with mkdocs_gen_files.open(f"modules/{name}/api.md", "w", encoding="utf-8") as page:
        page.write(api_page(name))
    nav = ["* [Overview](index.md)", *module_nav_entries(name), "* [API reference](api.md)"]
    with mkdocs_gen_files.open(f"modules/{name}/SUMMARY.md", "w", encoding="utf-8") as out:
        out.write("\n".join(nav) + "\n")


def modules_nav(names: list[str]) -> None:
    """The Modules tab: the hand-written overview, then one section per module."""
    index = (layout.REPO / layout.DOCS_DIR / "modules" / "index.md").read_text(encoding="utf-8")
    for name in names:
        if f"({name}/index.md)" not in index and f"({name}/)" not in index:
            log.warning(
                f"module '{name}' is not described in doc/modules/index.md: add a line saying, in plain "
                f"words, what it is for, linking ({name}/index.md)"
            )
    lines = ["* [Overview](index.md)", *(f"* [{name}]({name}/)" for name in names)]
    with mkdocs_gen_files.open("modules/SUMMARY.md", "w", encoding="utf-8") as out:
        out.write("\n".join(lines) + "\n")


def module_owning_models() -> dict[str, str]:
    """``pswamp_models.<pkg>`` packages a module publishes: package -> module folder.

    Those are rendered on the module's API page; rendering them twice would give
    each class two homes, and every cross-reference to it an ambiguous target.
    """
    owners = {}
    for name in layout.module_names():
        package = manifest(name)["tool"]["uv"]["build-backend"]["module-name"].split(".", 1)[1]
        if (layout.REPO / "models" / "src" / "pswamp_models" / package).is_dir():
            owners[package] = name
    return owners


def models_pages() -> None:
    """The Messages section: an overview of every producer package of pswamp_models,
    and one page for each that no module owns (a module's own are on its API page)."""
    root = layout.REPO / "models" / "src" / "pswamp_models"
    packages = sorted(p.name for p in root.iterdir() if (p / "__init__.py").is_file())
    owners = module_owning_models()
    rows, nav = [], ["* [Overview](index.md)"]
    for package in packages:
        module = f"pswamp_models.{package}"
        if package in owners:
            owner = owners[package]
            rows.append(f"| `{module}` | the [{owner}](../../../modules/{owner}/api.md) module's API page |")
            continue
        uri = f"reference/python/models/{package}.md"
        lines = [f"# `{module}`", "", f"::: {module}", "    options:", "      show_if_no_docstring: true", ""]
        with mkdocs_gen_files.open(uri, "w", encoding="utf-8") as page:
            page.write("\n".join(lines))
        mkdocs_gen_files.set_edit_path(uri, layout.edit_path(f"models/src/pswamp_models/{package}/__init__.py"))
        rows.append(f"| `{module}` | [its page]({package}.md) |")
        nav.append(f"* [{package}]({package}.md)")
    overview = [
        "# Messages",
        "",
        "Every message that crosses the transport or a socket is a versioned pydantic model in "
        "`pswamp-models`, in the package of whoever publishes it. The messages a module publishes are "
        "documented with that module; the others, shared by the core, the sources and the web backend, "
        "each have a page here.",
        "",
        "| Package | Documented on |",
        "|---|---|",
        *rows,
        "",
    ]
    with mkdocs_gen_files.open("reference/python/models/index.md", "w", encoding="utf-8") as page:
        page.write("\n".join(overview))
    with mkdocs_gen_files.open("reference/python/models/SUMMARY.md", "w", encoding="utf-8") as out:
        out.write("\n".join(nav) + "\n")


def web_api_page() -> None:
    """The web api: its socket channels as a table (OpenAPI has no notion of a socket),
    then its REST operations, rendered from the committed contract by neoteroi.

    No "Edit this page": the contract is generated (`pswamp api generate`).
    """
    contract = json.loads((layout.REPO / layout.DOCS_DIR / "api" / "openapi.json").read_text(encoding="utf-8"))
    rows = [
        f"| `{ch['path']}` | {ch['app']} | `{ch['message']['$ref'].rsplit('/', 1)[-1]}` |"
        for ch in sorted(contract.get("x-websocket-channels", []), key=lambda ch: ch["path"])
    ]
    lines = [
        "# Web API",
        "",
        f"The api between the web client and its server, version {contract['info']['version']}. It is "
        "generated from the server and committed as `doc/api/openapi.json`; "
        "[the client-server API](../the-client-server-api.md) explains it.",
        "",
        "**Two directions, two transports.** Everything a user triggers goes up as an HTTP `POST` under "
        "`/api/<app>/`, and is answered with a small `CommandAck`, never with state. Everything the server "
        "has to say comes down a WebSocket at `/api/<app>/ws`. Every request carries `?client_id=`.",
        "",
        "## WebSocket channels",
        "",
        "Each channel runs from the server to the client and carries one message, "
        "described with the other schemas at the end of this page.",
        "",
        "| Path | App | Message |",
        "|---|---|---|",
        *rows,
        "",
        "## Operations",
        "",
        "[OAD(./doc/api/openapi.json)]",
        "",
    ]
    with mkdocs_gen_files.open("reference/web-api.md", "w", encoding="utf-8") as page:
        page.write("\n".join(lines))


def _cell(text: str) -> str:
    """``text`` as one markdown line (a table cell): one line, ``|`` escaped, and ``<app>`` kept
    as text rather than read as an HTML tag."""
    return " ".join(str(text).split()).replace("|", "\\|").replace("<", "&lt;").replace(">", "&gt;")


def _sentence(text: str) -> str:
    """``_cell(text)`` with a capital first letter: the catalogue's phrases start a sentence here."""
    text = _cell(text)
    return text[:1].upper() + text[1:]


def _message_link(name: str, messages: dict) -> str:
    return f"[`{name}`](messages.md#{name.lower()})"


def _schema_type(schema: dict) -> str:
    """A JSON Schema property's type, in words, with each model linked to its section."""
    if "$ref" in schema:
        name = schema["$ref"].rsplit("/", 1)[-1]
        return f"[{name}](#{name.lower()})"
    if "const" in schema:
        return f"`{json.dumps(schema['const'])}`"
    if "enum" in schema:
        return " or ".join(f"`{json.dumps(value)}`" for value in schema["enum"])
    if "anyOf" in schema:
        options = [option for option in schema["anyOf"] if option.get("type") != "null"]
        text = " or ".join(_schema_type(option) for option in options)
        return f"{text} or null" if len(options) < len(schema["anyOf"]) else text
    kind = schema.get("type")
    if kind == "array":
        return f"list of {_schema_type(schema.get('items', {}))}"
    if kind == "object":
        values = schema.get("additionalProperties")
        return f"object of {_schema_type(values)}" if isinstance(values, dict) and values else "object"
    if kind == "string" and schema.get("format") == "date-time":
        return "date-time (UTC, ISO 8601)"
    return kind or "any"


def _fields(schema: dict) -> list[str]:
    required = set(schema.get("required", []))
    rows = ["| Field | Type | Required | Description |", "|---|---|---|---|"]
    for name, prop in schema.get("properties", {}).items():
        description = prop.get("description", "")
        if name == "version" and not description:
            description = "The schema version, pinned per message: a payload of another version fails validation."
        rows.append(
            f"| `{name}` | {_cell(_schema_type(prop))} | {'yes' if name in required else 'no'} | {_cell(description)} |"
        )
    return rows


def kafka_pages() -> None:
    """Reference > Kafka topics: how to read p-SWAMP off a broker, every app's topics, and every
    message with its fields and an example, all rendered from the committed catalogue
    (``doc/kafka/catalogue.json``, ``pswamp api generate``). No "Edit this page": it is generated."""
    catalogue = json.loads((layout.REPO / layout.DOCS_DIR / "kafka" / "catalogue.json").read_text(encoding="utf-8"))
    transport, keys, notes = catalogue["transport"], catalogue["keys"], catalogue["notes"]
    apps, messages, defs = catalogue["apps"], catalogue["messages"], catalogue["$defs"]
    example_app = "grid-monitor" if "grid-monitor" in apps else next(iter(apps))
    example_topic = next(
        (t["topic"] for t in apps[example_app]["topics"] if t["topic"].endswith(".result")),
        apps[example_app]["topics"][0]["topic"],
    )
    config = "\n".join(f"| `{name}` | `{value}` |" for name, value in sorted(transport["topic_config"].items()))
    acts_on_rows = "\n".join(f"| `{value}` | {_sentence(meaning)}. |" for value, meaning in catalogue["acts_on"].items())
    app_rows = "\n".join(
        f"| [{app}]({app}.md) | `{entry['pipeline']}` | {len(entry['topics'])} |" for app, entry in apps.items()
    )
    index = f"""# Kafka topics

What p-SWAMP publishes on a Kafka broker, for anyone who wants to read it from outside: a tool in another
language, a notebook, an agent. Everything on these pages is rendered from one generated file,
[`doc/kafka/catalogue.json`](../../kafka/catalogue.json), which is also the machine-readable version: every
topic of every app, who produces and who consumes it, and every message's JSON Schema and examples. It is
regenerated from the code by `uv run pswamp api generate`, and `pswamp check` fails while it is stale.
[The server data architecture](../../server-data-architecture.md) explains the design behind it.

!!! warning "A topic keeps about a minute"
    {_sentence(transport["retention"])}. p-SWAMP stores nothing it publishes: a consumer that wants
    a history keeps its own.

## The apps

Each app is one pipeline file, and the namespace of its topics.

| App | Pipeline file | Topics |
|---|---|---|
{app_rows}

The messages on them, with their fields and an example each, are on [Messages](messages.md).

## Reading a topic

- **When there is anything to read.** {_sentence(transport["enabled_by"])}.
- **Topic.** {_sentence(transport["topic"])}.
- **Record key.** {_sentence(transport["record_key"])}.
- **Record value.** {_sentence(transport["record_value"])}.
- **Headers.** {_sentence(transport["record_headers"])}.
- **Partitions.** {transport["partitions"]} per topic, so a topic is in order. Replication: {_cell(transport["replication_factor"])}.
- **Topics are made by p-SWAMP.** {_sentence(transport["topic_creation"])}.
- **Consumer.** {_sentence(transport["consumer"])}.
- **Versions.** {_sentence(transport["versioning"])}.

Each topic is created with:

| Setting | Value |
|---|---|
{config}

## Record keys

Every record's key is its run's: `{keys["format"]}`.

- **run**: {_cell(keys["run"])}.
- **run id**: {_cell(keys["run_id"])}.
- **stream**: {_cell(keys["stream"])}.
- **Following one run**: {_cell(keys["follow_one_run"])}.
- **Commands**: {_cell(keys["commands"])}.

For example: {", ".join(f"`{key}`" for key in keys["examples"])}.

## What a command acts on

Not every command has a counterpart in operating a real grid. Each one says what it acts on:

| Acts on | Meaning |
|---|---|
{acts_on_rows}

!!! note "Grid or simulation"
    The live grid is a simulation, so it takes two kinds of command. A **grid** command is an operation an
    operator performs on a real grid too, and the simulation carries it out. A **simulation** command, such as
    tripping a line or clearing a short circuit, only stages a scenario for the demonstration: on a real grid
    it is something that happens, not something anyone sends.

## Who produces and who consumes

{_sentence(notes["producers_and_consumers"])}.

The roles: {_cell(notes["roles"])}.

## An example

With the compose stack up (`uv run pswamp dev server`), its broker answers the host on `localhost:19092`.
`kcat` prints each record's key and value as it arrives:

```
kcat -b localhost:19092 -C -o end -t {example_topic} -f '%k %s\\n'
```

The same in Python, checking each value against the catalogue's schema
([aiokafka](https://aiokafka.readthedocs.io/) and [jsonschema](https://python-jsonschema.readthedocs.io/)):

```python
import asyncio
import json

import jsonschema
from aiokafka import AIOKafkaConsumer

catalogue = json.load(open("doc/kafka/catalogue.json", encoding="utf-8"))


def schema_of(message: str) -> dict:
    return {{"$defs": catalogue["$defs"], **catalogue["messages"][message]["schema"]}}


async def main() -> None:
    topic = "{example_topic}"
    entry = next(t for t in catalogue["apps"]["{example_app}"]["topics"] if t["topic"] == topic)
    schema = schema_of(entry["message"])
    consumer = AIOKafkaConsumer(topic, bootstrap_servers="localhost:19092", auto_offset_reset="latest")
    await consumer.start()
    try:
        async for record in consumer:
            value = json.loads(record.value)
            jsonschema.validate(value, schema)
            print(record.key.decode(), value["timestamp"])
    finally:
        await consumer.stop()


asyncio.run(main())
```
"""
    with mkdocs_gen_files.open("reference/kafka/index.md", "w", encoding="utf-8") as page:
        page.write(index)

    for app, entry in apps.items():
        lines = [
            f"# {app}",
            "",
            f"The topics of the `{app}` app, declared by `{entry['pipeline']}`. See [Kafka topics](index.md) for "
            "how to read them, and [Messages](messages.md) for what is on them.",
            "",
            "## Sources",
            "",
            "| Source | Module | Kind | Emits | Accepts |",
            "|---|---|---|---|---|",
        ]
        for source in entry["sources"]:
            if source["module"]:
                served = f"[`{source['module']}`](../../modules/{source['module']}/index.md)"
            else:
                served = f"relays `{source['relays']}`"
            lines.append(
                f"| `{source['name']}` | {served} | {source['kind']} | "
                f"{', '.join(_message_link(m, messages) for m in source['emits']) or '-'} | "
                f"{', '.join(_message_link(m, messages) for m in source['accepts']) or '-'} |"
            )
        lines += ["", "## Modules", "", "| Module | Reads | Emits | Sends | Accepts |", "|---|---|---|---|---|"]
        for module in entry["modules"]:
            cells = [", ".join(_message_link(m, messages) for m in module[key]) or "-" for key in ("reads", "emits", "sends", "accepts")]
            lines.append(f"| [`{module['name']}`](../../modules/{module['name']}/index.md) | {' | '.join(cells)} |")
        lines += [
            "",
            "## Topics",
            "",
            "A command's role also says what it acts on ([what that means](index.md#what-a-command-acts-on)).",
            "",
            "| Topic | Message | Role | Producers | Consumers | On Kafka |",
            "|---|---|---|---|---|---|",
        ]
        for topic in entry["topics"]:
            role = f"{topic['role']} ({topic['acts_on']})" if "acts_on" in topic else topic["role"]
            lines.append(
                f"| `{topic['topic']}` | {_message_link(topic['message'], messages)} | {role} | "
                f"{_cell(', '.join(topic['producers']) or '-')} | {_cell(', '.join(topic['consumers']) or '-')} | "
                f"{_cell(topic['on_kafka'])} |"
            )
        lines.append("")
        with mkdocs_gen_files.open(f"reference/kafka/{app}.md", "w", encoding="utf-8") as page:
            page.write("\n".join(lines))

    lines = [
        "# Messages",
        "",
        "Every message on a p-SWAMP topic: its topic (after the app's name), its schema version, what it is, "
        "its fields, and an example of its JSON exactly as it travels. The types its fields use follow at the end.",
        "",
        "p-SWAMP always sends every field, a missing value as `null`. *Required* says what someone publishing "
        "the message must give: a field that is not required has a default.",
        "",
    ]
    for name, message in messages.items():
        schema = defs[message["schema"]["$ref"].rsplit("/", 1)[-1]]
        lines += [
            f"## {name} {{ #{name.lower()} }}",
            "",
            f"Topic `<app>.{message['topic']}` · version `{message['version']}` · `{message['package']}`",
            "",
            message["description"],
            "",
            *(
                [f"**Acts on: {message['acts_on']}.** {_sentence(catalogue['acts_on'][message['acts_on']])}.", ""]
                if "acts_on" in message
                else []
            ),
            *_fields(schema),
            "",
        ]
        for example in message["examples"]:
            lines += ["```json", json.dumps(example, indent=2), "```", ""]
    types = sorted(name for name in defs if name not in messages)
    if types:
        lines += ["## Types", "", "What the messages' fields are made of.", ""]
        for name in types:
            schema = defs[name]
            lines += [f"### {name} {{ #{name.lower()} }}", "", schema.get("description", ""), ""]
            lines += [*_fields(schema), ""] if "properties" in schema else [f"`{_schema_type(schema)}`", ""]
    with mkdocs_gen_files.open("reference/kafka/messages.md", "w", encoding="utf-8") as page:
        page.write("\n".join(lines))

    nav = ["* [Overview](index.md)", *(f"* [{app}]({app}.md)" for app in apps), "* [Messages](messages.md)"]
    with mkdocs_gen_files.open("reference/kafka/SUMMARY.md", "w", encoding="utf-8") as out:
        out.write("\n".join(nav) + "\n")


def contributors_page() -> None:
    """Project > Contributors: everyone GitHub lists for the repository, with their avatar."""
    repo = layout.GITHUB.removeprefix("https://github.com/")
    people = contributors.fetch(repo)
    on_github = f"{layout.GITHUB}/graphs/contributors"
    lines = [
        "# Contributors",
        "",
        "Everyone who has contributed to p-SWAMP's code, as GitHub counts them, most "
        "contributions first. The list is read from GitHub each time the site is built.",
        "",
    ]
    if people:
        lines.append('<div class="pswamp-contributors">')
        for person in people:
            commits = f"{person.contributions} commit{'s' if person.contributions != 1 else ''}"
            lines += [
                f'  <a href="{html.escape(person.profile)}" title="{html.escape(person.login)}: {commits}">',
                f'    <img src="{html.escape(person.avatar)}&s=128" alt="" loading="lazy" width="64" height="64">',
                f"    <span>{html.escape(person.name)}</span>",
                "  </a>",
            ]
        lines += ["</div>", ""]
    else:
        lines += [f"The list could not be read when this site was built; see it [on GitHub]({on_github}).", ""]
    lines += [
        f"GitHub's own view, with each person's activity over time, is [on GitHub]({on_github}). "
        "To join them, see [Contributing](contributing.md).",
        "",
    ]
    with mkdocs_gen_files.open("project/contributors.md", "w", encoding="utf-8") as page:
        page.write("\n".join(lines))


for repo_path, uri in layout.COLLECTED_READMES.items():
    publish(uri, repo_path)
adr_nav()
for module in layout.module_names():
    module_section(module)
modules_nav(layout.module_names())
models_pages()
web_api_page()
kafka_pages()
contributors_page()
