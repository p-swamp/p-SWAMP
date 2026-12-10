# Architecture Decision Records

Short notes recording an architectural decision, why we made it, and what it
costs. One decision per file.

An ADR is a record of a moment, not documentation of the current system. Once
merged it is not edited — if we change our minds we write a new ADR and mark the
old one superseded, so the reasoning survives the decision. For how the system
works *now*, read `AGENTS.md` and the rest of `doc/`.

**Writing one:** copy `template.md`, name it `NNN-<decision>.md` with the next
free number (`003-use-openapi-contract-for-client-server-api.md`), keep it to a
page, and open a pull request like any other change.

**When:** a choice that is expensive to reverse, cuts across sub-teams, or would
make a newcomer ask "why on earth is it like this?". Everyday choices inside one
team's own code do not need one.

## Index

| ADR | Decision |
|---|---|
| [001](001-record-architecture-decisions.md) | Record architecture decisions |
| [002](002-use-python-backend-with-typescript-frontend.md) | Use a Python backend with a TypeScript frontend |
| [003](003-use-openapi-contract-for-client-server-api.md) | Use an OpenAPI contract for the client-server api |
| [004](004-use-a-monorepo.md) | Keep the project in a single monorepo |
| [005](005-workspace-models-modules-cli.md) | One uv workspace of models, module projects and a CLI |
| [006](006-make-a-source-a-module.md) | Make a source a `Module` subclass, still run in its run's process |
| [007](007-connect-modules-over-a-pub-sub-transport.md) | Connect modules over a replaceable pub/sub transport, with Kafka between processes |
| [008](008-make-every-message-a-versioned-json-model.md) | Make every message a versioned pydantic model, sent as JSON |
| [009](009-run-recordings-per-client-and-live-sources-shared.md) | Give each client its own run of a recording, and share one run per live source |
| [010](010-address-commands-by-class-acknowledge-on-acceptance.md) | Address a command by its class, and acknowledge it on acceptance |
| [011](011-report-operational-errors-in-a-tray.md) | Report operational failures on an error topic, shown in a tray on every page |
| [012](012-read-history-through-a-remote-data-contract.md) | Read a deployment's history through a small HTTP contract; p-SWAMP stores nothing |
| [013](013-put-a-cim-reference-id-on-each-frame.md) | Put a CIM reference id on each frame, never grid data |
| [014](014-keep-the-cim-graph-in-one-oxigraph-store-with-one-writer.md) | Keep the CIM graph in one Oxigraph store, with one writer, readable by every module |
| [015](015-relay-another-pipelines-live-run.md) | Let a pipeline relay another pipeline's live run instead of starting the feed again |
| [016](016-command-the-live-simulation-and-let-it-report-cim-edits.md) | Command the live simulation, and let it report what it did to the CIM graph |
| [017](017-take-measurements-from-the-grid-and-keep-scada-scans-unstamped.md) | Take the measurements from the grid's Operation profile, and keep SCADA scans beside the graph's version |
| [018](018-record-live-feeds-to-an-opt-in-duckdb-volume.md) | Record a live feed into an opt-in DuckDB volume, played back as a source |
| [019](019-keep-alarm-records-in-the-recorder-and-read-frames-where-they-are-kept.md) | Keep alarm records in the recorder, and read the monitor's past from wherever it is kept |
| [020](020-name-an-alarms-subject-as-data.md) | Name what an alarm is about as data, in an optional `subject` on `AlarmEvent` |
