# p-SWAMP (Power Stability Wide area Monitoring and Protection)

A platform for developing and testing WAMPAC applications, originally based on the research
project [NEWEPS](https://ri.diva-portal.org/smash/record.jsf?pid=diva2%3A1933825&dswid=2773).

**Documentation: <https://p-swamp.github.io/p-SWAMP/>**: what p-SWAMP is, how to try it,
every module, the API reference, and how to contribute ([CONTRIBUTING.md](CONTRIBUTING.md)).

Repository structure overview:

| Path | What it is                                                                                                                                                                                                                                                                                        |
|---|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`app/`](app/) | The client-server stack: a FastAPI server (`app/server-python/`) and a React web client (`app/client-web/`).                                                                                                                                                                                |
| [`models/`](models/) | `pswamp-models`: every message of the server data architecture, one package per producer.                                                                                                                                                                                                         |
| [`core/`](core/) | `pswamp-core`: transport, the module and source contracts, the run's router, pipelines.                                                                                                                                                                                                           |
| [`modules/`](modules/) | The analysis modules and the data sources, one Python project each (`modules/<name>/`). See its [index](modules/README.md).                                                                                                                                                                       |
| [`pipelines/`](pipelines/) | One pipeline file per app (`<app>.toml`): its modules, its sources, its enrichment.                                                                                                                                                                                                               |
| [`tools/`](tools/) | The `pswamp` command line, which is all of the repo's automation.                                                                                                                                                                                                                                 |
| [`grids/nordic44/`](grids/nordic44/) | A modified Nordic44 grid model (CGMES), with measurements, machine dynamics and a geographic layout. **CC BY-NC-SA 4.0, not Apache-2.0**: see its [README](grids/nordic44/README.md). |
| [`doc/`](doc/) | Documentation for the client-server stack. Start with [`doc/client-server-rig.md`](doc/client-server-rig.md), [`doc/module-cookbook.md`](doc/module-cookbook.md) when you want to work specifically with WAMPAC analysis modules. Architectural decisions are recorded in [`doc/adr/`](doc/adr/). |

`models/`, `core/`, `modules/*`, `tools/` and `app/server-python/` form one
[uv](https://docs.astral.sh/uv/) workspace with a single `uv.lock` at the repository
root.

The original single-process Python + Qt desktop application has been removed; it
is in the git history, last at commit `7fde789`.

## Quickstart

You need [uv](https://docs.astral.sh/uv/), plus Node.js for the web client and
docker or podman for the container. On Windows, macOS and Linux alike:

```
uv sync                       # every workspace member, into ./.venv
uv run pswamp --help          # the CLI: every command and group has --help
uv run pswamp check           # the static checks, what CI runs
uv run pswamp test server     # the unit tests of the server, models, core, modules and tools
uv run pswamp dev server      # the server on 127.0.0.1:8000 (in one terminal)
uv run pswamp dev client      # the web client with hot reload on http://localhost:5173 (in another)
```

A module is plain Python and runs from a script, with no server: this replays the
sample recording through the frame statistics module and plots it
(`modules/sample-replay/examples/replay_stats.py`):

```python
from pswamp_modules.frame_stats import FrameStatsModule
from pswamp_modules.sample_replay import SampleReplay

stats = FrameStatsModule()
results = [stats.run_one(frame).result for frame in SampleReplay().read()]
```

```
uv run --package pswamp-sample-replay --extra examples python modules/sample-replay/examples/replay_stats.py
```

To add to it: `uv run pswamp new module <slug> "<Label>"` (an analysis module and its
page), `... --source` (a data source), or `uv run pswamp new subapp <slug> "<Label>"`
(a page and its api). See [`doc/module-cookbook.md`](doc/module-cookbook.md) for more details on how to develop and test wampac modules.

## Licence

Apache-2.0 (see [LICENSE](LICENSE)), except `grids/nordic44/`. That folder holds a
modified version of Statnett's Nordic44 model and is under CC BY-NC-SA 4.0, which does
not allow commercial use. See [grids/nordic44/README.md](grids/nordic44/README.md).
[REUSE.toml](REUSE.toml) records the split. The grid is p-SWAMP's default, so the container
image built from this repository carries it, and its licence label names both licences.

### Building behind corporate proxy

If you experience a self-signed-certificate error while **building the Jena
image**, or `p-swamp` logs `CERTIFICATE_VERIFY_FAILED` / the grid never loads
at **runtime** (check `GET /api/cim-graph/layout`), the containers don't trust
your proxy provider's CA. Both the Jena image and the root `p-swamp` image need
it added — the Jena build fails immediately, while the root image builds fine
but fails later, when the running server tries to download the Nordic44 grid
model.

1. Add your `ca-certificates.crt` file to the `k8s/jena/docker/` folder.
2. Uncomment the `COPY`/`RUN update-ca-certificates` lines in both:
   - `k8s/jena/docker/Dockerfile` — `COPY <your-corporate-ca>.crt /usr/local/share/ca-certificates/corporate.crt`
   - `Dockerfile` — `COPY k8s/jena/docker/<your-corporate-ca>.crt /usr/local/share/ca-certificates/corporate.crt`
     (note the extra `k8s/jena/docker/` prefix here: this Dockerfile's build
     context is the repo root, not that folder)

Don't commit your own CA certificate.

**NOTE:** This code is being developed as part of ongoing research, and thus
contains experimental features. Use at your own risk!
