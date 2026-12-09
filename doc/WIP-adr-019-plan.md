# WIP: implementing ADR-019, in steps

ADR-019 (proposed, branch `docs(adr)/recording-alarms-and-measurements`) keeps
alarms, operator actions and module results in the recorder, and serves the
monitor's past through the shell's time. This file plans how it lands. Delete it
when the last step is merged.

## Where it starts

On `main`: the recorder (#31, ADR-018, `MESSAGES`, the second tap) and the GUI
stack (#53 to #58: the shell, `MonitorTime`, `DASHBOARDS`,
`AlarmEvent.subject`, ADR-020). The steps below are each a pull request on top.

`feat/alarm-capture` is not merged as it is. It conflicts with the GUI stack in
about 30 files, and ADR-019 retires its capture store. Only its `AlarmAction`
commits (`7babfb7`, `0784865`) are carried over, in step 2.

## Steps

**1. The recorder keeps records (branch `feat/adr-019-alarm-records`).** Done.
- `AlarmEvent.recordable = True`.
- `MAX_AGE_DAYS`: a segment last written longer ago goes. It is swept also while
  nothing is written, since a recorder of alarms can be quiet for days.
- Recording without `PmuFrame` is tested, in the recorder and in the core: a tape
  of results alone, and two tapes on one feed.
- **ADR wording to settle:** the ADR asks for "a retention limit by age,
  separately per topic". This step does it per recorder: records kept for a year
  and results kept for 30 days are two recorders on one feed, each with its own
  `MESSAGES` and `MAX_AGE_DAYS`. That needs no rewriting of segments to drop one
  table. If the ADR agrees, its consequence line can say so.

**2. An operator's action is a message.** Done, without `origin`.
- Carry over `AlarmAction` (`7babfb7`) and publishing it on the live run
  (`0784865`, `LIVE.act`). In `live.py`, the action is applied in the same
  fold as an `AlarmEvent`. `AlarmAction` is `recordable = True`.
- `AlarmEvent.origin` (live run, or an offline run with its id and who started
  it), optional within `v1`, as ADR-020 expects. It can wait for step 6 if
  nothing reads it before. Deferred to step 6: nothing reads it yet.

**3. The grid monitor always runs a recorder of records.** Done.
- A pipeline file cannot give a source settings today; they come only from the
  environment. Either `[[sources]]` gets a `settings` table (the environment
  still overrides), or `DIR` gets a default. Prefer the first: it is a decision
  about pipeline files, and the place to say `FEED = "rtsim"` and `MESSAGES`.
- `DIR` is an `emptyDir` in `k8s/base`, a container path in compose and CI. A
  volume is a deployment's overlay (`docker-compose.recording.yml` gets a
  records recorder beside the frames one).
- AGENTS.md: "persists nothing" becomes "persists nothing unless a volume is
  mounted", and the recorder's paragraph changes with it. ADR-018 is amended by
  ADR-019 here.

**4. The alarm list survives a restart.** Done.

Steps 2 to 4 are one pull request (branch `feat/adr-019-grid-monitor-records`),
stacked on step 1. What they settled is below.
- At start, `LiveGrid` replays `read_messages(cutoff, ["alarm.event",
  "alarm.action"])` into a fresh `AlarmStore`, before it follows the run. It runs
  off the loop, since it is a DuckDB read.
- Each recorded alarm's dashboard comes from `DASHBOARDS`, by the class of its
  module's results. The server learns the module's class from the recorded
  results, as it does live. An alarm with neither opens on Overview.
- A history endpoint over the recorder for alarms older than the cutoff:
  `GET /api/islanding/alarms/history?start&end`, a pydantic reply, in the
  contract.

**5. The shell's past time (with the GUI's author).** Next. Settle first, with
the GUI's author, whether a provider fetches a window or plays the past over a
socket; a fetch for the time window and islanding is the simplest start.
- `MonitorTime` gets `past`. The providers read a window from the recorder (the
  recent tier) or a history source (frames). Whether that is a fetch or a socket
  that plays is the GUI's choice. This side gives one endpoint per provider that
  takes `start`/`end`.
- The alarm view becomes the alarm's dashboard at a past time. The capture store
  is not carried over (step 2 above), so nothing has to be retired.

**6. Older tier and scripts.** Recomputing a window off the loop and storing the
result, the POST that imports a script's alarms, and min/max decimation in the
remote data contract. Each is its own pull request, and the last is a change to
the contract.

## What steps 2 to 4 settled

They were prototyped on the GUI stack before it was merged (branch
`proto/adr-019-grid-monitor`, local, to be deleted), then carried onto step 1
by cherry-pick. Beyond the steps above:

- **A pipeline file gives a source settings**: `[sources.settings]`, written as
  the environment writes them (a list is a list), refused when the source does
  not declare the setting, and overridden by `{NAME}_{SETTING}`.
  `ConfiguredSources.build(name)` builds one source alone, for a reader that is
  not a run (the server reading `records`).
- **`DIR` defaults to `<tempdir>/pswamp-recorder`**, so the grid monitor records
  in every deployment with no compose or k8s edit (`/tmp` is writable in the
  pod). A volume is a deployment's `RECORDS_DIR`/`RESULTS_DIR`;
  `docker-compose.recording.yml` points both at its volume. Each recorder writes
  in a subfolder named after itself, so they can share one.
- **`grid-monitor.toml` has two recorders on `rtsim`**: `records` (alarm events
  and actions, 365 days, a segment a day) and `results` (the four modules'
  results, 30 days). Two, not one with an age per topic, which is how this
  settles the ADR's "retention by age, separately per topic".
- **Dashboards come from the pipeline file**, by its modules' output classes, at
  start. A restored alarm has its dashboard before its module speaks, with no
  read of the recorded results. A module that is recorded but no longer in the
  file opens on Overview. This is simpler than the ADR's "learn it from the
  recorded results".
- **A restored open alarm is cleared when its module is next heard**, as for a
  module restarted under a running server ("Alarm cleared: the server was
  restarted."). That clearing is made by the server, not published, so it is
  not recorded: after another restart the alarm opens and clears again.
  Accepted for now.
- **`AlarmStore` is fed messages only** (`event`, `act`) and applies an event
  it already holds once, so restoring can overlap the live run. The follower
  subscribes before it restores.
- **`GET /api/islanding/alarms/history?start&end`** (default: the last week)
  folds the recorded events into an `AlarmList`, at most 2000 alarms.
- **Contract:** the wire's `AlarmEvent` (a step in the panel's alarm history) is
  renamed `AlarmEntry`. With two classes of one name the generator qualified
  both (`pswamp_web__wire__AlarmEvent`), and the client used neither. The
  contract merge ignores a `"default": null` that FastAPI leaves out of a
  reply's schema and pydantic writes in the socket's.
- **Not in it:** `origin`, the shell's past time, any client change.

## Alignment with the GUI

- `subject` round-trips through the recorder as `JSON`; a recorded alarm keeps it.
- No alarm record carries a dashboard slug. It is derived from `DASHBOARDS`, as
  the GUI stack does live.
- A dashboard reads only through the shell's providers, so step 5 changes
  providers, not dashboards.
