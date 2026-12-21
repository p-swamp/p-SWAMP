# ADR-021: Publish a generated catalogue of the Kafka topics, with an example of every message

- Status: Proposed
- Date: 2026-12-08

## Context

Between processes, p-SWAMP's modules talk over Kafka
([ADR-007](007-connect-modules-over-a-pub-sub-transport.md)), one topic per
message class per app, each record keyed by its run and valued by the message's
JSON ([ADR-008](008-make-every-message-a-versioned-json-model.md)). Everything a
reader needs is in the code: the topic name in `Transport.topic`, the key in
`pswamp_core.keys`, who publishes and who reads what across `pipelines/*.toml`
and each module's `inputs`, `outputs` and `commands`. Nowhere was it written
down in one place. Someone who wanted to read p-SWAMP off a broker (a tool in
another language, a notebook, an agent, and later an MCP server) had to read the
code first. The web api already solved the same problem for its own half with a
generated, committed contract ([ADR-003](003-use-openapi-contract-for-client-server-api.md)).

## Decision

We will generate a **Kafka topic catalogue** from the code and commit it as
`doc/kafka/catalogue.json`, kept current as the api contract is.

- `pswamp_core.catalogue` builds it from the pipeline files and the installed
  modules: per app, its sources, its modules and every topic, with the message
  on it, its producers, its consumers and when it reaches Kafka at all; per
  message, its topic, version, description, examples and JSON Schema (2020-12,
  under `$defs`); and the transport's naming, record key and value, and topic
  configuration. It ignores the deployment's environment (`<APP>_SOURCES`,
  `<APP>_EXTRA_MODULES`), so it describes the pipeline files, not one
  deployment.
- `uv run pswamp api generate` writes it with the api contract, `pswamp new
  module` regenerates it, and `pswamp check` fails while it is stale.
- **Every message has an example of its own**, in its wire form, and **every
  field a description** (except `version`, explained once). The example is not
  written whole: each field gives a typical value beside its description
  (`Field(description=..., example=...)`), the base classes give theirs once,
  a class's `__example__` adds what only makes sense in context, and
  `pswamp_models.common.example_of` assembles the message's example from them.
  A field with neither an example nor a default gets a neutral placeholder
  inferred from its type (`0`, `""`, `[]`, an enum's first member), so a
  message never misses the catalogue for want of one. Tests in
  `models/tests/` enforce the descriptions, and warn loudly about every
  inferred example, naming the field, so it is replaced by a realistic one.
- **Every command says what it acts on** (`Command.acts_on`): `grid` (an
  operation an operator performs on a real grid too), `simulation` (it only
  stages a scenario in the live simulation, such as a line trip or a short
  circuit, and has no real-world counterpart), `replay` or `module`. The live
  grid is a simulation, so its topics carry both real control and demonstration
  control, and a reader must be able to tell them apart.
- The documentation site renders it under Reference > Kafka topics, and
  publishes the JSON file beside the pages.

## Consequences

- An outside consumer needs the catalogue and a broker address, not the code.
  The JSON Schema validates a record in any language.
- The file is large (about 150 kB) and changes with any message, module or
  pipeline file. It changes in the same pull request, so a review shows what a
  change does to the topics.
- Writing a message now means giving each field a description and, unless it
  has a default, an example. That is the cost of a complete catalogue. Many of
  the people writing messages are not software engineers: one value per field,
  next to the field, is the smallest form of it we found, and the error says
  which field to complete.
- The examples also reach the api contract, wherever a message is in it.
- Producers and consumers are what the pipeline files declare. Readers outside
  a pipeline, such as the web backend's pages, are not listed, and the catalogue
  says so.
- An MCP server for describing the topics and peeking at them can be built on
  the file alone, with a broker connection only for the peek.

## Alternatives considered

- **AsyncAPI.** It is the standard for message-driven apis and has viewers and
  generators. It is also a second, more verbose spec format, and who consumes
  each topic only partly fits it. An AsyncAPI document can be derived from the
  catalogue if a tool needs one.
- **A schema registry (Confluent).** One more service to run in every
  deployment, which [ADR-008](008-make-every-message-a-versioned-json-model.md)
  avoided. It would hold the schemas but not the topology, keys or examples.
- **A whole example per message**, written as a dict in pydantic's
  `json_schema_extra`. It was the first form. Every command's example repeated
  the fields all commands share, every result's the envelope, the dict was
  often longer than the fields it described, and a renamed field had to be
  changed in every example that used it. An example per field, assembled, has
  none of that and reaches the same JSON Schema `examples`.
- **A live endpoint serving the catalogue.** It would describe one deployment
  rather than the code, cannot be reviewed in a diff, and needs a running
  server.
- **Examples synthesised from the schemas, alone.** No effort, but `"string"`
  and `0` tell a reader nothing about a PMU frame. They remain only as the
  fallback for a field that gives none, warned about in the tests.
