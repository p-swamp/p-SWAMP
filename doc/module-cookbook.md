# Module cookbook

How to add an analysis module to the server data architecture, show its
results on a page, send it commands, and run it in a process of its own.
`doc/server-data-architecture.md` explains the pieces; this is the recipe.

It goes in two parts, then recipes:

1. **The module**: the server side. Write the analysis and test it, without
   the pipeline running.
2. **The frontend**: the web API and the page that show the module's results.
3. **Further recipes**: commands, chaining, several inputs, batch queries, a
   worker of its own, scaling, data sources and adding to a pipeline.

The examples come from two apps:
- **`peak-frequency`**: what the generator writes below. One module, one page.
- **The PMU test streamer** (the projects `modules/frame-stats/`,
  `modules/excursion/` and `modules/range-summary/`, its pipeline file
  `pipelines/pmu-test-streamer.toml`, its sources `modules/sample-replay/`,
  `modules/live-synthetic/` and `modules/remote-history/`; its web API in
  `app/server-python/src/pmu_test_streamer/`): the reference
  example, with three modules. `FrameStatsModule` computes each
  frame's statistics, `ExcursionModule` watches those statistics for the
  frequency leaving its band, and `RangeSummaryModule` summarizes a time range
  of a recording on command.

## Generate the starting point

```
uv run pswamp new module peak-frequency "Peak frequency"
```

This writes a working app, registers it everywhere, regenerates the api
contract and runs `pswamp check`.

The module, a project of its own in `modules/peak-frequency/`. Part 1 is about these:

| File | What it holds |
|---|---|
| `models/src/pswamp_models/peak_frequency/results.py` | what the module publishes: the result body and its envelope, `PeakFrequencyResult` |
| `modules/peak-frequency/pyproject.toml` | the project, `pswamp-peak-frequency`: its dependencies and its `pswamp.modules` entry point |
| `modules/peak-frequency/README.md` | what it reads, emits and accepts; its parameters |
| `modules/peak-frequency/src/pswamp_modules/peak_frequency/module.py` | the module: what it reads, what it publishes, `process`. Its analysis is a placeholder: the station with the highest frequency |
| `modules/peak-frequency/tests/test_peak_frequency_module.py` | the module's tests |
| `modules/peak-frequency/examples/run_peak_frequency.py` | the module run from a plain script, no server |
| `pipelines/peak-frequency.toml` | the pipeline file: the app's name, its modules (by entry-point name), its sources |

The project joins the workspace by itself (`"modules/*"`), becomes a
dependency of the server (so its entry point is installed where the pipeline
file is loaded), and the generator re-locks (`uv lock`).

A starting frontend, in `app/`:

| File | What it holds |
|---|---|
| `app/server-python/src/peak_frequency/api.py` | the web API: the run registry, the socket's state message |
| `app/server-python/tests/test_peak_frequency.py` | the web API's test |
| `app/client-web/src/pages/peak-frequency/` | the page at `/peak-frequency` and its socket hook |

The frontend files give the module a page from the start: it shows the
module's latest result, and needs no change while you work on the module.
Part 2 comes back to them.

The registrations: entries in `server.py`, the route table, the nav,
`lib/servers.ts`, and the module-worker's lists in `docker-compose.yml` and
`k8s/base/p-swamp.yaml`.

## Part 1: The module

A module is one project, `modules/<slug>/`, holding its code
(`src/pswamp_modules/<pkg>/`, a portion of the `pswamp_modules` namespace, so no
`src/pswamp_modules/__init__.py`), its tests, its README and its examples, and
nothing else. It imports the core and the models only: never the web backend
(`shared`, `fastapi`, `pswamp_web`) or another module. A worker then hosts the
module without loading the server. `tools/tests/test_tools_layering.py` fails
if one does.

So the work in this part needs no server, no broker and no browser: write the
analysis, and run its tests.

### Write the analysis

In `modules/peak-frequency/src/pswamp_modules/peak_frequency/module.py`, replace
`highest_frequency`, and the result body it fills in
`models/src/pswamp_models/peak_frequency/results.py`. Keep the analysis a plain
function and `process` a thin adapter: the function is then testable with plain
values.

```python
class PeakFrequencyModule(Module):
    name = "peak-frequency"                 # its identity in results, logs and the tray
    inputs = (PmuFrame,)                    # what it reads
    outputs = (PeakFrequencyResult,)        # what it publishes: a ResultEnvelope[PeakFrequencyBody]

    def process(self, frame: PmuFrame) -> PeakFrequencyBody | None:
        columns = frame.header.columns(measurement="f")     # the layout rides in every frame
        ...                                                 # return None to publish nothing
```

- `process` is plain synchronous code. It returns the body; the base class
  wraps it in the declared envelope whose `ResultEnvelope[T]` matches it. It
  may also return a list (several outputs), or any other class declared in
  `outputs` as it is (a command, say). Returning an undeclared class is an
  error, reported on the tray.
- A module may read several inputs: `inputs = (A, B)` with one `@on(A)` /
  `@on(B)` handler each, or named inputs combined by a join,
  `inputs = {"pmu": PmuFrame, "se": StateEstimate}` with
  `join = Latest(trigger="se", max_age={"pmu": 1.0})` and
  `def process(self, *, pmu, se)`. See "Read several inputs", below, and
  `core/src/pswamp_core/modules.py`.

- The layout is in `frame.header`. A module that derives something from it
  (column indexes) re-derives it when `frame.header.header_id` changes; the
  streamer's `frame_stats/module.py` does.
- The CIM reference for the frame is `frame.header.cimReferenceId`, and the CIM
  Analog of column `i` is `frame.header.analog[i]` (when the pipeline ties frames to
  the graph). To read the grid, set `cim = True` and depend on `pswamp-core[cim]`:
  `self.cim_repo` is a LazyCIM repository of the instance's own, which reads and never
  writes (only the web backend writes the graph), and keeps what it read until the
  graph changes. **The core keeps it up to date, not the module**: before each input
  or command, a repository whose graph changed has what changes (SSH, SV) marked stale,
  so the call reads the edit, about `PSWAMP_CIM_POLL` (0.2 s) after it was made. A
  module that derives something from the graph (an index built in `setup`) rebuilds it
  in `cim_changed()`, which the core calls just then.
  `self.cim_repo.from_mRID(frame.header.analog[i]).Terminal.ConnectivityNode`
  goes from a column to the grid.
- A result class is a `ResultEnvelope[Body]` subclass with
  `version: Literal["v1"] = "v1"`. Its name is its topic
  (`PeakFrequencyResult` → `peak.frequency.result`), and the browser's type is
  generated from it.
- Every field says what it is and gives a typical value:
  `Field(description="Its frequency, in Hz.", example=50.012)`, with `Field`
  from `pswamp_models.common` (a list is written as a list:
  `example=[401.7, -3.42]`). The message's example, exactly as it travels, is
  put together from them; a field with a default needs no example, and the
  fields every message or result has already give theirs. What only makes
  sense for the whole message goes in `__example__` on the class: the
  generated result has `__example__ = {"app": {"name": "<your module>"}}`.
  Keep the examples true when you change the body. A field with neither an
  example nor a default gets a placeholder from its type (`0`, `""`, `[]`),
  and `models/tests/` warns loudly, saying which field. Replace it with a
  realistic value: the examples are what the
  [Kafka topic catalogue](reference/kafka/index.md) shows someone reading the
  topic from outside, and a `0` tells them nothing.

### Test it without the pipeline

```
uv run pswamp test module peak-frequency
```

This runs the module's own `tests/` and nothing else, with the server's pytest
config. `uv run python modules/peak-frequency/examples/run_peak_frequency.py`
runs it from a plain script.

Three levels, bottom up. The generated `tests/test_peak_frequency_module.py` has the first
two:

1. **The analysis**: call the function with plain values.

   ```python
   assert highest_frequency(["a", "b", "c"], [49.9, 50.1, 50.0]) == ("b", 50.1)
   ```

2. **The module**: build a `PmuFrame` by hand (the `frame()` helper in the
   generated tests) and call `run` (or `run_one`) directly: no loop, no
   transport. It returns exactly what a host would publish.

   ```python
   result = PeakFrequencyModule().run_one(frame([49.9, 50.1, None]))
   assert (result.result.station, result.result.frequency_hz) == ("s1", 50.1)
   ```

   A module with state, or one that sends a command, is driven the same way:
   `run` and `run_command` in the order under test, checking every output.
   `modules/excursion/tests/test_excursion_module.py` does.

3. **The module, hosted**: a `ModuleHost` over an `InMemoryTransport`. Publish
   a frame on the input topic and read the result off the output topic. There
   is still no server, source or player. It checks what the first two cannot:
   the topics, the run key, and the result envelope.

   ```python
   import asyncio

   from pswamp_core.host import ModuleHost
   from pswamp_core.transport import InMemoryTransport
   from pswamp_core.util.tasks import cancel_and_wait
   from pswamp_models.peak_frequency import PeakFrequencyResult
   from pswamp_modules.peak_frequency import PeakFrequencyModule

   async def test_hosted_over_the_transport():
       broker = InMemoryTransport()
       host = asyncio.create_task(ModuleHost(PeakFrequencyModule, broker, app="peak-frequency").serve())
       await asyncio.sleep(0)  # let the host subscribe
       with broker.subscribe(PeakFrequencyResult, app="peak-frequency", key="client-1") as results:
           await broker.publish(frame([49.9, 50.1]), app="peak-frequency", key="client-1")
           key, result = await asyncio.wait_for(results.get(), 5)
       await cancel_and_wait(host)
       assert key == "client-1" and result.result.station == "s1"
   ```

   The in-memory transport passes every message through JSON, so a result
   that would not survive Kafka fails here.

For more, see the streamer's tests, in each module project: a chained module
(`modules/excursion/tests/`), a batch query (`modules/range-summary/tests/`),
and the sources (`modules/sample-replay/tests/` and the others).

### Run it from a script

A module is plain synchronous code, so a script needs no server, no transport and
no event loop. The canonical example is
`modules/sample-replay/examples/replay_stats.py`: it replays the sample
recording through `frame-stats` and plots the mean frequency.

```python
from pswamp_modules.frame_stats import FrameStatsModule
from pswamp_modules.sample_replay import SampleReplay

stats = FrameStatsModule()
results = [stats.run_one(frame).result for frame in SampleReplay().read()]
plt.plot([r.mean_frequency_hz for r in results]); plt.show()
```

```
uv run --package pswamp-sample-replay --extra examples python modules/sample-replay/examples/replay_stats.py
uv run --package pswamp-sample-replay --extra examples python modules/sample-replay/examples/replay_stats.py --save fs.png
```

(`--extra examples` brings matplotlib and the frame-stats module, which the
source itself does not need.) `SampleReplay().read()` is an iterator of
`PmuFrame`s; `run_one` is `run` for the common single-output case, and returns
the envelope the host would publish, so `.result` is the body. The generated
`modules/peak-frequency/examples/run_peak_frequency.py` is the same shape for
your module. If a module cannot be driven like this, it is doing too much.

**Your example over another module's data: name it, don't import it.** A module
imports no other module, and its examples are the place that habit is learnt. To
feed yours from the live grid simulation (or any source, or another module), name
it by its entry point with `pswamp_core.scripts`, and give your project an extra
that installs it:

```python
from pswamp_core.scripts import source

sim = source("rtsim-from-cim", repo=repo)   # kwargs go to the class's constructor
for frame in sim.read(end=...):
    peak.run_one(frame)
```

```toml
[project.optional-dependencies]
rtsim = ["matplotlib>=3.8", "pswamp-core[oxigraph]", "pswamp-rtsim-from-cim"]
```

A source that reads the CIM graph takes the script's own LazyCIM repository
(`repo=`); `pswamp_core.cim.prepare(repo)` readies it (machine dynamics, PMU
Analogs). `modules/frame-stats/examples/rtsim_frame_stats.py` does all of it
over Nordic44 in an embedded Oxigraph store, and edits the graph mid-run.

### Its pipeline file, and its sources

`pipelines/peak-frequency.toml` is the app's pipeline, as data. It names the
modules by their entry-point names (`uv run pswamp modules list` shows what is
installed) and the sources, the first being the one a run starts on:

```toml
app = "peak-frequency"
modules = ["peak-frequency"]

[[sources]]
name = "live"
module = "live-synthetic"
```

A source is a module too (a `SourceModule`, which is a `Module` with no inputs), named by its entry point.
`PEAK_FREQUENCY_SOURCES` (`name:entry-point,...`), when set,
replaces the `[[sources]]` list, and each source reads its own
`{NAME}_{SETTING}` variables (`LIVE_PATH` for the source named `live`). An `[enrich]` table with `cim = true`
ties every frame to the CIM graph: its model id, and the Analog of each column (the streamer's file has one).
`uv run pswamp pipelines validate` loads the file as the server does and says
what is wrong with it: a module that is not installed, or one that reads a
class nothing in the pipeline produces.

- A **live** source is shared: one run, one module instance, results for
  everyone.
- A **recording** (`sample-replay`, a `Playable` history source)
  gets a run per client, starting paused, so its page needs the player's
  controls (part 2).

### Watch it run

Restart `uv run pswamp dev server` (a new package
needs a rebuild) and open `http://127.0.0.1:8000/peak-frequency`, the
generated page as built into the image. Results arrive at once, from the one
shared live run. From then on, a saved edit under `modules/`, `pipelines/`
reloads the server and restarts the workers.

- **Logs.** The host logs `hosting peak-frequency for peak-frequency: reads
  pmu.frame, publishes peak.frequency.result`, then `instance started for key
  live.live` and `instance dropped for key …`. Under compose they are in
  `docker compose logs module-worker`; in one process, in the server's.
- **The error tray.** A `process` that raises is logged, and an `ErrorEvent`
  goes to the tray of every client watching that run. The module carries on
  with the next input. A `setup` that raises is reported the same way; the
  instance is dropped, and the first input five seconds later builds a new one.
- **Falling behind.** When the module's input queue drops frames, or frames
  arrive more than 2 s after they were sent, it reports on the tray: once on
  falling behind, every 5 s while behind, once on catching up. Tune it with
  `keep_up = KeepUp(max_input_age_s=..., report_every_s=...)`, or
  `keep_up = None` to stay quiet.

### Document it

The module is on the [documentation site](https://p-swamp.github.io/p-SWAMP/)
with nothing to configure, as a section of the Modules tab:

- **Its README is the overview page.** Write it to be read on its own: what the
  module is for, what it reads, emits and accepts, its parameters, how to run it.
  Relative links to its code and examples work there as on GitHub.
- **Its docstrings are its API reference** (Google style: `Args:`,
  `Returns:`, `Raises:`), with those of its messages in `pswamp_models`.
- **A `docs/` folder beside the README is optional**, for what does not fit in
  one page: a design note, a worked example with figures. Every `.md` in it
  becomes a page of the section, and every other file (an image) is published
  beside it; a `docs/SUMMARY.md` (a bullet list of links) sets their order,
  alphabetical otherwise. `index.md` and `api.md` are taken.
- **One line in `doc/modules/index.md`** says, in plain words, what the module
  is for. The generator adds it; reword it. The site's build fails on a module
  that page does not mention.

`uv run pswamp docs serve` previews the site as you write.

## Part 2: The frontend

The generator wrote a web API and a page. How a result gets from the module
to the screen:

```
PeakFrequencyModule           publishes a PeakFrequencyResult on its topic
  → the client's run          keeps the latest: run.latest.get(PeakFrequencyResult)
  → state_message()           builds a PeakFrequencyState                (api.py)
  → /api/peak-frequency/ws    pushes it, on connect and after every change
  → usePeakFrequencySocket()  types it as Wire['PeakFrequencyState']
  → PeakFrequencyPage         renders it
```

State comes down the socket; commands go up as POSTs.
`doc/the-client-server-api.md` explains that seam.

| File | What it holds |
|---|---|
| `app/server-python/src/peak_frequency/api.py` | `REGISTRY` (a run of the pipeline per client), `PeakFrequencyState` and `state_message` (what the socket pushes), the `/ws` endpoint |
| `app/server-python/src/peak_frequency/__init__.py` | what `server.py` picks up: `router`, `lifespan`, and `WS_MESSAGE`, which puts the state model in the api contract |
| `app/client-web/src/pages/peak-frequency/usePeakFrequencySocket.ts` | the socket hook: opens the socket, types its message |
| `app/client-web/src/pages/peak-frequency/PeakFrequencyPage.tsx` | the page |
| `App.tsx`, `components/AppLayout.tsx`, `lib/servers.ts` (in `app/client-web/src/`) | the route, the nav entry, `PEAK_FREQUENCY_WS_PATH` and `PEAK_FREQUENCY_API_PATH` |

### Start the dev loop

Two terminals, the server first:

```
uv run pswamp dev server      # the server, Kafka and the workers, on 127.0.0.1:8000
uv run pswamp dev client  # the web client with hot reload, on http://localhost:5173
```

Open `http://localhost:5173/peak-frequency`. A saved edit to the page shows
at once; a saved edit to `api.py` reloads the server. The api contract is not
reloaded: the next step regenerates it.

### Shape the page's state

`PeakFrequencyState` in `api.py` is the one message the socket carries:

```python
class PeakFrequencyState(BaseModel):
    type: Literal["state"] = "state"
    player: PlayerStatus = Field(description="Which source is open, and where it is.")
    result: PeakFrequencyResult | None = Field(description="The module's latest result; null until the first.")


def state_message(run: PipelineRun) -> PeakFrequencyState:
    return PeakFrequencyState(player=run.status(), result=run.latest.get(PeakFrequencyResult))
```

- To show more, add a field and fill it in `state_message`. Another module's
  result is one more `run.latest.get(...)`; the streamer's `state_message`
  carries three.
- Then run `uv run pswamp api generate`. It rewrites
  `doc/api/openapi.json` and `app/client-web/src/api/schema.ts`, which the
  page's type comes from. Run it after changing the result body in
  `pswamp_models.peak_frequency` too. It also rewrites the Kafka topic
  catalogue, `doc/kafka/catalogue.json`. Commit all three files.
- Keep the state a pydantic model. A dict would drop the app out of the
  contract while the page keeps working.
- Nothing warns of a stale contract while you work: the dev client does not
  type-check. `uv run pswamp check` does.

### Change the page

```tsx
export function PeakFrequencyPage() {
  const { state, connected } = usePeakFrequencySocket()
  const result = state?.result?.result
  ...
```

- `state` is `Wire['PeakFrequencyState']`, generated from the Python model.
  The field names are the server's (`frequency_hz`); the hook does not rename
  them.
- `state.result` is the envelope (`timestamp`, `app`), and
  `state.result.result` the body `process` returned.
- `state` is null until the first message, and `result` until the first
  result. Render both cases.
- Components come from `@/components/ui/` (shadcn). What only this page uses
  stays in its folder, imported relatively.
- What the page needs beyond the latest message (the last header, a history)
  is derived in the hook. `usePmuStreamSocket.ts` keeps the last header.
- A control is a POST that becomes a command: "Send it commands", below.
- A page over a recording needs the player's controls (play, pause, step,
  seek). Copy them from the streamer: the POSTs in its `api.py`, the
  functions in `usePmuStreamSocket.ts`, the buttons in
  `PmuTestStreamerPage.tsx`.

### Test it

1. **The web API**: `app/server-python/tests/test_peak_frequency.py`, generated.
   The whole server in-process (`TestClient`, in-memory transport, the module
   hosted in the server), a result arriving on the page's socket.

   ```
   uv run pswamp test server -k peak_frequency    # this and the module's tests
   ```

   For more, see `app/server-python/tests/test_pmu_test_streamer.py`: POSTs,
   409s, seek and step, two clients on live, a module command, and its
   refusal on the error tray.
2. **The types and the contract**: `uv run pswamp check`. It fails where
   the page reads a field the state no longer has, and while the contract is
   stale.
3. **The page in a browser**: a Playwright spec in `e2e/`, run by
   `uv run pswamp test playwright` against the compose stack. The
   generator writes none. The page marks its readout `data-testid="result"`;
   `e2e/pmu-test-streamer.spec.ts` is the example of a page over a pipeline.

## Further recipes

### Send it commands

Three steps: the module, the web API, the page.

**1. The module takes it.** A command is a class in the module's models
(`pswamp_models.excursion` here), listed in `commands`, and applied in `handle`. The streamer's `ExcursionModule` takes
one, which turns its auto-pause on or off:

```python
class AutoPauseCommand(Command):
    version: Literal["v1"] = "v1"
    enabled: bool

class ExcursionModule(Module):
    commands = (AutoPauseCommand,)

    def validate(self, command):          # raise CommandRefused to refuse it
        ...

    def handle(self, command):            # the returned body is published with its request_id
        self.auto_pause = command.enabled
        return self._state()
```

Test it without the pipeline:
`module.run_command(AutoPauseCommand(enabled=True))`, then `run`.

**2. The web API posts it.** The POST builds the command, and
`dispatch_command` publishes it on its topic under the client's key:

```python
@router.post("/excursion/auto-pause", operation_id="pmu_test_streamer_auto_pause", responses=COMMAND_RESPONSES)
async def auto_pause(client_id: ClientId, body: AutoPauseBody) -> CommandAck:
    return dispatch(AutoPauseCommand(client_id=client_id, enabled=body.enabled))
```

`dispatch` there is `dispatch_command(REGISTRY, command, logger)`. It,
`ClientId`, `CommandAck` and `COMMAND_RESPONSES` come from `shared`.

**3. The page calls it.** Regenerate the contract, then add a function to the
page's hook:

```ts
const setAutoPause = useCallback(
  (enabled: boolean) =>
    fireCommand(
      'pmu-test-streamer',
      postCommand(`${PMU_STREAM_API_PATH}/excursion/auto-pause`, { body: { enabled } }),
    ),
  [],
)
```

`postCommand` is typed against the contract: a wrong path or body is a `tsc`
error. `fireCommand` logs a POST that fails. Disable the control while the
socket is closed, since a POST without a run answers 404. The result arrives
as the next state, not in the POST's answer.

- A module command is checked where the module runs, so the POST answers 200
  when it is accepted, with the command's `request_id`. A refusal comes back
  as an `ErrorEvent` on the tray, carrying that id.
  Player commands are checked before publishing, and a refusal is a 409.
- **A module can command the player** by returning a player command, declared
  in its `outputs`. `ExcursionModule` returns `PauseCommand` beside its result
  when the frequency leaves its band. The pipeline refuses a module that sends
  a command nothing in it takes.

### Keep state across frames

An instance lives as long as its client's run, and its host tells it when the
stream starts over:

- `reset()` runs before the first input after a seek, a step back, a loop to
  the start, a switch of source or a live feed reopened. Clear what came from
  the stream (a window, a count); keep settings. A join's inputs are cleared
  for you.
- `async def teardown()` runs when the host drops the instance: its run
  closed, went idle, or a new run of the same client replaced it. Release
  what `setup` took.

```python
class ExcursionModule(Module):
    def reset(self):              # a seek: the count starts over, auto-pause stays
        self.excursions = 0
        self._in_band = True
        self._deviation = None
```

A script reading a second recording through the same instance calls
`reset()` itself.

**A setting survives a worker restart** when its command is marked sticky. A
restarted worker builds a fresh instance, and the run sends it the last
command of each sticky class again:

```python
class AutoPauseCommand(Command):
    sticky = True                 # a setting: applying it twice changes nothing
    version: Literal["v1"] = "v1"
    enabled: bool
```

Leave an action (summarize this range, step) unsticky.

### Chain it onto another module

A chained module reads another module's results instead of raw frames. Set
its `inputs` to that module's result class, and list both modules in the
pipeline.

The streamer's two frame-rate modules are the example:

- `FrameStatsModule` reads each `PmuFrame` and publishes a `FrameStatsResult`:
  the mean, lowest and highest frequency across the stations at that instant.
- `ExcursionModule` reads each `FrameStatsResult`. It checks whether the mean
  frequency is within ±0.005 Hz of 50 Hz, counts each time it leaves that
  band, and publishes both as an `ExcursionResult`.

```python
class ExcursionModule(Module):
    name = "excursion"
    inputs = (FrameStatsResult,)            # what FrameStatsModule publishes
    outputs = (ExcursionResult, PauseCommand)

    def process(self, stats: FrameStatsResult) -> Excursion | list | None:
        mean = stats.result.mean_frequency_hz
        ...
```

```toml
# pipelines/pmu-test-streamer.toml
modules = ["frame-stats", "excursion", "range-summary"]
```

So the streamer's data runs frame → frame stats → excursion.

- **The link is a topic.** `FrameStatsModule` publishes on
  `pmu-test-streamer.frame.stats.result`, and `ExcursionModule`'s host reads
  that topic. Neither module holds a reference to the other.
- **So they can run apart**: in one worker, or each in its own.
- **The run key carries through.** A result computed from client 42's frame
  is published under key 42, and the chained module's instance for that
  client reads it.
- **The order in `modules=` does not matter.**
- **Each link is a hop over the transport**, so a chained module sees an
  instant a little later than the module before it.

### Read several inputs

A module that needs more than one kind of message picks one of two styles.

**Independent inputs**: each message is handled on its own, and the module keeps
whatever state it needs between them.

```python
class Monitor(Module):
    name = "monitor"
    inputs = (PmuFrame, AlarmEvent)         # two classes, so each needs a handler
    outputs = (MonitorResult,)

    @on(PmuFrame)
    def on_frame(self, frame: PmuFrame) -> Reading | None: ...

    @on(AlarmEvent)
    def on_alarm(self, alarm: AlarmEvent) -> None: ...
```

**Simultaneous inputs**: the inputs are named, and a **join** combines them into
one call. `Latest` makes one call per message of the trigger input, with the
newest message of each other input beside it. This is illustrative, since there
is no SCADA or state-estimation producer in `pswamp_models` yet (the two are
stand-in messages; `PmuFrame` is real):

```python
class ScadaSnapshot(DataModel):          # a stand-in: a real one lives in pswamp_models/<producer>/
    version: Literal["v1"] = "v1"
    breakers_open: int

class StateEstimate(DataModel):
    version: Literal["v1"] = "v1"
    voltage_kv: float

class Margin(BaseModel):
    margin_kv: float
    breakers_open: int

class MarginResult(ResultEnvelope[Margin]):
    version: Literal["v1"] = "v1"

class SecurityMargin(Module):
    name = "security-margin"
    inputs = {"pmu": PmuFrame, "scada": ScadaSnapshot, "se": StateEstimate}
    join = Latest(trigger="se",                         # one call per StateEstimate
                  max_age={"pmu": 1.0, "scada": 10.0},  # seconds, against the trigger's timestamp
                  missing="skip")                       # or "none": pass None for a missing or stale input
    outputs = (MarginResult,)

    def process(self, *, pmu: PmuFrame, scada: ScadaSnapshot, se: StateEstimate) -> Margin:
        return Margin(margin_kv=se.voltage_kv - 380.0, breakers_open=scada.breakers_open)
```

From a script or a test, hand the bundle over by name, or feed the messages as a
host would and let the join decide:

```python
m = SecurityMargin()
m.run_one(pmu=frame, scada=scada, se=estimate).result   # the bundle by name: no join
m.run(frame); m.run(scada)                              # [] and []: only the trigger makes a call
m.run(estimate)                                         # the join: [MarginResult], or [] if an input is stale
```

- **Age is message time**, not wall time, so a replay behaves like the live feed
  it recorded. An input newer than the trigger counts as fresh.
- **Only the trigger is queued** in a host; the other inputs just replace the
  newest of their kind. A fast stream cannot back up behind a slow trigger.
- Every input class needs a producer in the pipeline, or `Pipeline.load`
  refuses it (`uv run pswamp pipelines validate`).

### Read data yourself: a batch query

A module that sets `reads_sources = True` gets `self.sources` (a `SourceSet`
over the pipeline's sources, of its own) before `setup`. It can answer a command by
reading a range:

```python
async for frame in await self.sources.consume(start, end): ...
```

`RangeSummaryModule` is the example: command-only (no `inputs`). Reading the
sources awaits, so it answers in `async def ahandle` instead of `handle`. The
worker hosting it needs the app's `<APP>_SOURCES`, and the settings of
the sources that names (`REMOTE_URL`, ...), since it builds the set itself.

### Run it in its own worker

A worker is the server's image running `python -m pswamp_core.worker`. It
hosts the modules named in `PSWAMP_WORKER_MODULES`, from the pipeline files named
in `PSWAMP_WORKER_PIPELINES` (relative to its working directory, `pipelines/`). The generator put `peak-frequency` in the shared
`module-worker`, beside the streamer's modules. To give it a process of its
own:

**1. Add a worker that hosts only it.** In `docker-compose.yml`:

```yaml
  peak-frequency-worker:
    build: .
    image: p-swamp:latest
    command: ["python", "-m", "pswamp_core.worker"]
    working_dir: /workspace/p-SWAMP/pipelines    # outside the server's src/; the pipeline files are here
    environment:
      <<: *transport
      PSWAMP_WORKER_PIPELINES: "peak-frequency.toml"
      PSWAMP_WORKER_MODULES: "peak-frequency"
    depends_on:
      kafka:
        condition: service_healthy
    restart: unless-stopped
    cpus: 1.0
    mem_limit: 512m
    develop: *worker-watch       # defined on module-worker, so place this after it
```

In `k8s/base/p-swamp.yaml`, copy the `p-swamp-module-worker` Deployment,
rename it (`metadata.name`, every `app:` label, the container), and set the
same two variables. Keep its `envFrom` (the Kafka address comes from it, see
the comment on `p-swamp-hosts` in that file):

```yaml
          envFrom:
            - configMapRef:
                name: p-swamp-hosts
          env:
            - name: PSWAMP_TRANSPORT
              value: kafka:pswamp_core.transport.kafka:KafkaTransport
            - name: KAFKA_BOOTSTRAP_SERVERS
              value: $(PSWAMP_KAFKA_HOST):9092
            - name: PSWAMP_WORKER_PIPELINES
              value: peak-frequency.toml
            - name: PSWAMP_WORKER_MODULES
              value: peak-frequency
          resources:
            requests:              # what the scheduler reserves for the pod
              cpu: "100m"
              memory: "192Mi"
            limits:                # the most it may use
              cpu: "1"
              memory: "512Mi"
```

`doc/server-data-architecture.md` ("A module in a worker of its own") has a
whole Deployment to copy.

**2. Take it out of the shared worker.** Remove `peak-frequency` from
`module-worker`'s `PSWAMP_WORKER_MODULES` (and its pipeline from
`PSWAMP_WORKER_PIPELINES`), in compose and in k8s. A module named in two
workers is run by both: every result arrives twice.

**3. Apply it.** `docker compose up -d` (or restart
`uv run pswamp dev server`), or `kubectl apply -k
k8s/overlays/minikube`. The image, the module, its web API and its page are
unchanged. The new worker logs `hosting peak-frequency for peak-frequency: …`.

A module that reads the sources also needs them there: the app's
`<APP>_SOURCES` and the settings of the sources it names. The streamer's
`batch-worker`, which hosts `range-summary`, is the example.

### Scale it

What a worker of its own lets you change, for that module alone:

- **More memory.** Raise `resources.limits.memory` (k8s) or `mem_limit`
  (compose). A worker rests at about 30 MB. On top of that comes the module's
  own state, once per run key: one instance per client on a recording, one in
  total on a live source. A pod that passes its limit is killed and restarted;
  its instances are rebuilt on the next input, without what they had counted.
- **More CPU.** Raise `resources.limits.cpu` or `cpus`. A module's `process`
  runs on one event loop unless the module sets `blocking = True`, so more
  than one core helps only an analysis moved off the loop ("A CPU-heavy
  module", below).
- **Isolation.** A slow or crashing module stalls or restarts its own worker
  and nothing else. The server, the pages and every module not chained onto
  it carry on; its own results stop until it is back.
- **Its own node or schedule.** It is an ordinary Deployment, so
  `nodeSelector`, priorities and the rest apply to it alone.

What it does not let you change yet: **the number of replicas**. Keep
`replicas: 1` for each worker. Topics have one partition and workers no
consumer group, so two replicas would each read every input and publish every
result twice. A module scales up, not out.

### A CPU-heavy module

`process` runs on the worker's event loop, so a slow one stalls every other
module in that process.
- Give it a worker of its own, with a CPU limit.
- Run the analysis off the loop: `blocking = True` on the module runs
  `process` and `handle` in a thread; for pure-Python work, a
  `ProcessPoolExecutor` inside `process`.
- An instance still takes one call at a time, threaded or not. While a long
  `process` runs, a command for that instance waits, and inputs queue under
  the module's overflow policy (the oldest are dropped past `maxsize`).
- With numpy or scipy in a pool, set `OPENBLAS_NUM_THREADS=1`: BLAS's own
  threads per call multiply the CPU and collapse throughput.
- Watch the tray: falling behind is reported.

### Plug in a data source

A source is a module too: a `SourceModule` (a `Module` with no inputs, run
in its run's process rather than by a host), a project in `modules/`, found by
its entry point.

- **Your own store, over HTTP:** implement
  `doc/remote-data-integration-contract.md` and name `remote-history` in
  `<APP>_SOURCES` (`remote:remote-history`) with `REMOTE_URL`. Nothing in this
  repo changes.
- **In Python:** `uv run pswamp new module my-recording "My recording" --source
  [--playable]` writes the project (`modules/my-recording/`: a `SourceModule`
  yielding synthetic frames, its entry point, a README, tests that run
  `pswamp_core.testing.SourceConformance`, and an `examples/` script reading it
  with a plain `for frame in source.read()`) and a pipeline file,
  `pipelines/my-recording.toml`, that names it in `[[sources]]`. Replace the
  synthetic data with a read of yours:

  ```python
  class MyRecordingSource(Playable, SourceModule):  # drop Playable for a live source
      name = "my-recording"
      kind = "history"                            # or "live"
      outputs = (PmuFrame,)
      env_settings = (EnvSetting("PATH", "The file to serve", kind="path"),)   # {SOURCE}_PATH

      def coverage(self) -> TimeRange:            # a history says what it holds: [first, end)
          return self.recording.coverage

      def read(self, start=None, end=None):       # plain code; or `async def aread` when the data is async
          for frame in self.recording.frames:
              if TimeRange(start, end).contains(frame.timestamp):
                  yield frame
  ```

  Write `read` **or** `aread`; the base derives the other, so a script iterates
  `source.read()` and the host awaits `aread`. A history says what it holds in
  `coverage`, and answers `read_envelope` (a window thinned for a chart) from its
  `read` unless you override it with a faster read of your own store.
  `--playable` adds the `Playable` mixin, so a history is replayed
  paced, seekable and looping in a run (play, pause, step, seek, speed), and has
  a `PLAYER` setting (false: the player does not offer it); a live
  source is not playable and a run simply follows it. Set `blocking = True` on a
  source that waits on a file or a socket; a live feed written as `read` is
  refused without it, since its `read` would hold the event loop while it waits.
  `modules/sample-replay/` (history,
  playable) and `modules/live-synthetic/` (live) are the worked examples.
- **A live source that takes commands:** list them in `commands` (the classes
  in your producer's package of `pswamp_models`), refuse what does not apply in
  `validate` (`CommandRefused`, before the command is published: a 409), and
  apply them in `async def ahandle`, which may return what to announce. Say
  anything else beside the frames by yielding it from `aread`, a class declared
  in `outputs` after `PmuFrame`. The commands reach the source's shared run,
  whichever page sent them, and a source not running refuses them; the web API
  sends one with `shared.dispatch_live(app, source, command, log)`.
  `modules/rtsim-from-cim/` is the worked example (ADR-016).
- **Using it:** it is installed with the workspace (`uv sync`), and a pipeline
  names it, by entry point, in its `[[sources]]`, or `<APP>_SOURCES` replaces the
  list at run time (`PMU_TEST_STREAMER_SOURCES=sample:sample-replay,mine:my-recording`).
  Each source reads its own `{NAME}_{SETTING}` variables (`MINE_PATH` for the
  source named `mine`). Run **one source at a time** per run: the page's
  `SwitchSourceCommand` selects it.

### Add it to a pipeline

A pipeline is the file `pipelines/<app>.toml`. To add a module to an existing app,
install the project (it is a workspace member, so it already is) and list its
entry-point name:

```toml
# pipelines/pmu-test-streamer.toml
app = "pmu-test-streamer"
modules = ["frame-stats", "excursion", "range-summary", "peak-frequency"]   # + the new one

[[sources]]
name = "sample"
module = "sample-replay"
```

Then `uv run pswamp pipelines validate`. It loads the file as the server and the
workers do, and refuses the mistakes that would only surface at run time: a name
that is not installed, a class two modules both publish, a command nothing
takes, a class a module reads that nothing produces. Add the module to the
worker's `PSWAMP_WORKER_MODULES` if a worker should host it, and to the app's
dependencies (`app/server-python/pyproject.toml`) if the server loads the
project. `uv run pswamp modules list` shows every name a file can use.

### Trying a module from outside the repo

A module can start life in a project of its own, outside this repo, with the core,
the models and the sources it needs installed as path dependencies on a checkout.
There it runs from scripts and tests against simulated frames, as any module does.
To see it in the full stack before it moves in, point the dev loop at that project:

```
uv run pswamp dev server --extra-modules ../my-prototype                      # joins pipelines/grid-monitor.toml
uv run pswamp dev server --extra-modules ../my-prototype --pipeline <app>     # or another pipeline
```

PATH is one project (a folder with a `pyproject.toml`) or a folder of them. Each
declares its modules the way a project under `modules/` does, in
`[project.entry-points."pswamp.modules"]`. For as long as the command runs:

- **The image installs it.** PATH is passed as the `extra-modules` build context,
  which replaces the Dockerfile's empty stage of that name, and each project in it
  is installed editable under `/workspace/extra-modules`. The project's own
  `[tool.uv.sources]` are ignored (`--no-sources`), so its `pswamp-*` dependencies
  are met by what the image already has. Its third-party dependencies come from the
  index, and every package the image locked stays at its version: a dependency that
  needs another version fails the build, naming it. The project's `.dockerignore`
  applies, so keep its `.venv/` out of it, or every build sends it.
- **The pipeline lists it.** `<APP>_EXTRA_MODULES` (`GRID_MONITOR_EXTRA_MODULES`)
  is set on every service, and adds the modules to the file's list wherever it is
  loaded (`pswamp_core.pipeline_config.extra_modules`). Every check of the file
  still applies.
- **A worker of its own hosts it.** `extra-modules-worker`, a copy of
  `module-worker`, hosts only the extra modules. An edit of a project's `src/` is
  synced in and restarts it; an edit of its `pyproject.toml` rebuilds the image.

Nothing is written into the repo. The command runs the stack from the resolved
compose configuration (`docker compose config`, your override included), changed
as above, in a temporary file. Its results are on the transport like any module's
(topic `<app>.<model topic>`). No page shows them until the module moves in and a
page or panel reads them. It needs Docker Compose v2, which knows build contexts.

The project can carry the stack's configuration too, such as the grid it loads,
in a compose file of its own. Run the command from the project, through the
checkout's CLI:

```
uv run --project ../p-swamp pswamp dev server --extra-modules . -f compose.override.yml
```

`--compose-file`/`-f` adds a file after the repo's own, `docker-compose.override.yml`
included. Unlike `docker compose -f`, a relative path in it is relative to that
file's folder, not to the repo. Each added file is first resolved alone, against
its own folder (`compose config --no-consistency`), and then merged.

A module meant to move in is written to the same rules as one here: it imports
the core, the models and third-party libraries only, and its messages are
pydantic `DataModel`s with a pinned `version` (kept beside the module until the
move, then in `pswamp_models`). Moving it is then a matter of
`uv run pswamp new module` and putting its code where the generated code is.

## When it does not work

| Symptom | Likely cause |
|---|---|
| The page shows no result, and the server logs nothing about the module | No host for it. With Kafka, the module is not in any worker's `PSWAMP_WORKER_PIPELINES`/`PSWAMP_WORKER_MODULES`. |
| Results arrive twice as often | Two workers host the same module. |
| A result field never reaches the page | The contract is stale: run `uv run pswamp api generate`. |
| A POST answers 404 | The page's socket is not open: a command never builds a run. |
| A module command does nothing | It was refused where the module runs: see the tray, or the worker's log. |
| The worker exits with code 2 | No broker (`PSWAMP_TRANSPORT` unset: the server hosts modules then), a pipeline file it cannot load (it says why; `uv run pswamp pipelines validate`), or nothing to host. |
| Tests or builds fail oddly | Docker's disk is full: `docker system df`. |
