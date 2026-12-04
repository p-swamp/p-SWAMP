# ADR-019: Keep alarm records in the recorder, and read the monitor's past from wherever it is kept

- Status: Proposed
- Date: 2026-11-27, revised 2026-12-04

## Context

An operator must be able to open an alarm from a week ago, or older, and see what happened:
the measurements around it, the module's assessment, and what operators did with it. Today
none of that outlives the server process. The alarm list (`pswamp_web.stores.AlarmStore`)
and each alarm's capture (`grid_monitor/capture.py`, branch `feat/alarm-capture`: every
station's f, |V| and ∠V at full rate, plus each islanding assessment) are kept in memory. A
restart loses them, and only the newest 20 captures are kept, at most 15 min each. Memory sets
the limit as well: 20 captures of 10 min on Nordic44 take about 350 MB.

The grid monitor is becoming a shell with one dashboard per module (branches
`feat/gui-2-monitor-shell` to `feat/gui-5-oscillation-dashboard`). The shell shows the grid
at a time read from the URL (`MonitorTime`, `monitorTime.ts`). Only `live` exists so far. A
`past` time, with a playhead, where its results come from and the module's parameters, is
planned beside it, and the shell's data providers will then read "the recorder or a replay
job" instead of the live sockets, without a dashboard knowing which. An alarm opens on its
module's dashboard (`/<slug>?alarm=<uuid>`). The server finds that dashboard from the class
of results the module publishes (`DASHBOARDS` in `grid_monitor/live.py`), so a module knows
nothing of the GUI. An alarm says what it is about in `subject` ([ADR-020](020-name-an-alarms-subject-as-data.md)).

There are two deployments, and they differ in where the measurements live:

- **Simulation.** The frames come from `rtsim` and exist nowhere else. If p-SWAMP does not
  keep them, nobody does.
- **A live PMU feed with an archive behind it.** The deployment already stores months of
  frames and serves them through the remote data contract (ADR-012). A copy in p-SWAMP would
  duplicate that archive.

In both, alarms, operator actions (`AlarmAction`) and module results are p-SWAMP's own, so
only p-SWAMP can keep them. The recorder (ADR-018) can store any message whose class says
`recordable = True`, and every module result body is (`MESSAGES`, branch `feat/recorder`).
`AlarmEvent` and `AlarmAction` are not.

Module results are also expensive to recompute and read by many. The mode bank, for one,
fits a model to every window, and several operators open its alarm within minutes of it
being raised, when it matters most that the view opens at once. Weeks later the same alarm
is opened rarely, and waiting a few seconds for it is acceptable.

Running a module over older data, for example to find the events of last March, is wanted
later. It need not be a shared run, nor be started from the GUI. Its alarms should still be
viewable in the GUI.

## Decision

**We will keep p-SWAMP's own records in the recorder, in every deployment.** These are the
alarms (`AlarmEvent`, with its `subject`), operator actions (`AlarmAction`) and module
results. Both alarm models become `recordable = True`. The grid monitor's pipeline gets a
recorder, fed by its live run, whose `MESSAGES` name these topics.

**We will serve the monitor's past through the shell's time, and an alarm is one use of
it.** A dashboard at a `past` time reads the same things it reads live, from a history
source and the recorder instead of the live run. The alarm view is the alarm's dashboard at a
past time around the alarm, with the alarm open, so its time slider is the shell's playhead,
not a store of its own. How a provider asks for a window (a fetch, or a socket that plays) is
the GUI's choice, made when `past` is added to `MonitorTime`; this ADR decides where the data
comes from.

**We will read measurements from a history source that is named in configuration, never
from a copy of our own.** The recorder and `remote-history` are both history sources
(`read(start, end)`, `coverage()`), so the server does not need to know which one it is
reading. The pipeline file names which source holds the records and which holds the frames:

- simulation: the same recorder, with `PmuFrame` in its `MESSAGES`;
- live feed with an archive: a `remote-history` source, and the recorder does not keep frames.

When no source of frames is configured, the monitor offers no past time, and an alarm's
view shows live data only and says that no capture is available.

**We will serve a past time's results in two tiers.**

- **Recent:** the results the module published are read back from the recorder. Nothing is
  computed when the dashboard is opened.
- **Older, or other parameters:** once the stored results have expired, or when the past time
  names parameters other than those the module ran with, the server reads the frames from
  the history source and runs the module over them with its ordinary synchronous call (the
  shell's "replay job"). The read starts the module's window ahead of the playhead, so the
  window is full by then. The computation runs off the event loop, and its result is stored,
  so the next viewer reads it.

What the operator acted on is never recomputed. The alarm, and the assessment in force when
it was raised, are kept for as long as the alarm. Only the stream of results around the alarm
expires. Each stored result records its module's version and parameters, so a recomputation
can be told apart from what was shown live. A recomputation numbers what it finds afresh, so a
`subject` key that is a run's own number (the mode bank's `mode_id`) is matched by what it
stands for (frequency and damping), as ADR-020 says.

**We will find a recorded alarm's dashboard as we find a live one's**, from the class of
results its module publishes, so the recorded alarm carries no GUI slug. At start the server
learns each module's class from the recorded results, as it does from the live run. An alarm
whose module's results are neither live nor recorded opens on Overview.

**We will keep the alarm list in memory, and fill it from the recorder at start.** The
panels read `AlarmStore` on every wake-up, and it stays the only state they read. At start,
the server replays the recorded alarms and actions since a cutoff into a fresh store, so
active alarms and their acknowledgements survive a restart. Older alarms are listed by a
history endpoint over the recorder, not held in the store.

**We will retire the in-memory capture store** (`AlarmCaptures`) once the shell has a past
time served from a history source. Until then it stays as it is. The alarm view keeps
extending its chart from the live stream while the playhead is at its right end
(`useAlarmCapture.ts`), so the recorder's flush delay is not visible.

**We will let a script's alarms join the live alarm list.** Running a module over older data
is a script, as every module already supports: a history source's `read(start, end)` into
the module's `run()`. The script sends each alarm it raises to the server with a POST command,
naming its module by entry point, which tells the server the module's results class and so
its dashboard. The server publishes the alarm on the live run, as it does an operator's
`AlarmAction`. Every alarm says where it came from (`origin`: the live run, or an offline run
with its id and who started it). An imported alarm has a key (module, parameters, start time),
so running the same period twice adds nothing.

**We will run the recorder in the grid monitor always, and make a persistent volume
optional.** Its `DIR` may be a temporary directory (`emptyDir` in k8s, a container path in
compose and CI). With one, the stack behaves as today: everything is gone after a restart, on
disk instead of in memory. With a volume mounted, history is kept. This amends ADR-018, under
which the recorder runs only when a deployment opts in.

## Consequences

- An alarm from weeks or months ago can be opened, in both deployments, within the
  recorder's retention for its records and the archive's for its frames. So can any
  dashboard at any past time in that range, not only around an alarm.
- The grid monitor's memory no longer grows with alarms: up to about 350 MB on Nordic44 moves
  to disk or to the archive.
- The stack writes files in every deployment, temporary unless a volume is mounted. The
  rule "nothing depends on the volume being present" still holds. "The stack persists
  nothing" becomes "the stack persists nothing unless a volume is mounted".
- The recorder needs a retention limit by age, separately per topic (for example results 30
  days, alarms and actions longer). Today it has only a size limit (`MAX_BYTES`).
- The recorder must be tested recording without `PmuFrame`.
- **The remote data contract needs min/max decimation.** It can now select stations (the
  remote PMU API, #29), but not thin them. A 10-minute Nordic44 alarm is about 30,000
  timestamps of every station, which is hundreds of MB of NDJSON. That is too much to draw a
  2,000-point overview. Until the contract can thin, the overview is computed once, when the
  alarm clears, and stored as a small record of its own. Recomputing a module still reads its
  stations at full rate, which is the cost of the older tier.
- A recomputed result may differ from what was shown when the alarm was raised, if the module
  changed in between. The stored alarm and its assessment at the time are the record of what
  the operator saw. The recomputation is an analysis, labelled with its module version and
  parameters.
- A dashboard written for live data works at a past time unchanged, as long as it reads only
  through the shell's providers (the GUI's rule that a dashboard opens no socket). One that
  opens a socket of its own shows live data at every time.
- Operator names and notes become stored records with a retention period. Access to them, and
  how long they are kept, follows the rules on personal data.
- Several branches have to reach `main` first: the recorder with its message selection
  (`feat/recorder`, which also brings ADR-018), the monitor shell and `subject` (the GUI
  branches, with ADR-020), and `AlarmAction` with the capture (`feat/alarm-capture`). The
  last predates the shell, and its alarm view has to move onto the dashboards.
- Running a module over older data in the GUI, or as a shared run, stays out of scope. It
  would need a decision on how per-user runs relate to the shared alarm list (ADR-009). The
  older tier is not that: it is the server computing a result for a window, not a run.

## Alternatives considered

- **Keep captures in memory only:** an alarm is lost at restart or after 19 newer ones, and
  memory grows with the grid's size.
- **A past view for alarms only, apart from the shell's time:** two ways to look at the
  past, and every dashboard would need an alarm-specific path besides its live one.
- **Record every frame continuously in both deployments:** about 17 GB a day uncompressed on
  Nordic44, and a duplicate of the archive in a live deployment.
- **Record frames only around alarms, as a disturbance recorder does:** right for the
  simulation when continuous recording is too large. It can be added to the recorder later
  without changing this decision, since the monitor reads through a history source either
  way. The past time then exists only around alarms.
- **Keep both the in-memory capture and the recorder:** two implementations of the capture
  endpoints, and two copies of the same data, to test and keep equal.
- **Record each alarm's dashboard slug with the alarm:** simple, but a module, or the alarm
  record, would then carry a GUI name, and renaming a dashboard would strand old alarms.
- **Derive the alarm list from the recorder on every read:** too slow for the panels' wake-ups,
  one flush behind, and no list at all if the recorder fails.
- **Always recompute results, never store them:** the newest alarms, which are read by the
  most people and needed quickest, would cost the most.
- **Let the script write its alarms to the recorder directly:** a second writer, and the live
  list would not hear of them. Publishing on the run keeps one path for every change to the
  alarm list.
