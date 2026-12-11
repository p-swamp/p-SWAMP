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

**5. The shell's past time.** In progress (on `feat/adr-019-grid-monitor-records`).
- **Done, to be tried: the frames endpoint.** `GET /api/time-window/history?start&end&channels&points`
  reads the pipeline's source `frames` (a recorder fed by `rtsim`, opt-in in
  `docker-compose.recording.yml`; 404 without it). Channels are asked for by a
  new `Channel.key`, `station|channel|measurement`, since a column's index moves
  when the simulation rebuilds its model. The reply (`TimeWindowHistory`) is
  `series` at full rate, or `low`/`high` per bucket of `bucket_s`; `missing`
  lists keys no recorded layout has. The thinning is the recorder's
  (`read_envelope`), in DuckDB. Caps: `points` ≤ 20,000, and points × channels
  × 2 ≤ 1,000,000 (413). Not done: a source without `read_envelope` (a
  `remote-history`) gets 501.
- **Done, to be tried: `MonitorTime` has `past`**, a playhead `at` in the URL
  (`?time=past&at=<ISO>`). The time-window provider fetches the 30 s ending at
  it, into the buffer the socket fills, so the frequency dock, the alarm's
  chart, the oscillation traces and the grid view's island heights all show
  the past with no change of their own. The shell shows `MonitorTimeBar` in the
  past: the window, ±10 s steps, back to live, and that only the frequencies
  are recorded yet. The alarm dock's "Show details" moves the
  playhead to 20 s after it. The live socket stays open meanwhile.
- **Done, to be tried: every provider reads the past.** `GET
  /api/{islanding,line-outage,oscillations,phasors}/past?at=`, each in its
  socket's message shape (islanding's without the alarm list:
  `IslandingPast`), read by one client hook, `usePastState`. The server folds
  the `results` recorder with `folds.py`, as the live follower does
  (`grid_monitor/past.py`): the last islanding assessment of the 30 s before
  `at`, the outage log of the hour before, the oscillation results of the
  10 minutes before; phasors are the last frame of `frames`, coloured by the
  islands then. The alarm list and the module statuses stay live. Each read
  folds from scratch per playhead: cheap at these lookbacks, worth measuring
  on Nordic44's results.
- **Done, to be tried: the slider.** Under the time bar: a range input over
  the open alarm's span, from a minute before its start to a minute after its
  end (an open alarm: to now, growing), or with no alarm open ten
  minutes before the playhead to five after, moved on when the playhead leaves
  it. Behind it, the band of every station's frequency over the span (one
  `history` fetch of 600 buckets, folded across channels), the alarm's start
  and end, and the 30 s window. A drag commits on release; the keyboard
  works. The ±10 s steps stay.
- **Done: a span that ends at now grows** (an open alarm, or a playhead near
  the present): every 10 s while watched, with the last band kept up while the
  next loads. An alarm that ends meanwhile settles at a minute past its end.
- **Done, to be tried: any time, not only an alarm's.** A History button in
  the map's title bar opens the past just behind now; the playhead can be
  typed; the slider zooms from 5 min to 24 h around the playhead, to the open
  alarm's span, or to everything recorded (`GET /api/time-window/coverage`,
  the `frames` recorder's first and last frame), and pans by half its width.
  A gap in the recording is left empty in the band. A playhead panned out of
  the span is dimmed and the label says which way it is.
- **Done, to be tried: alarms marked on the band.** Each alarm over the span,
  from the `records` recorder (`GET /api/islanding/alarms/history`, read
  again when the span moves by a minute) and the live list: a tick at its
  start and a strip as long as it lasted, strong for the dashboard showing.
  A mark opens the alarm on its dashboard, with the playhead 20 s after its
  start (`AFTER_ALARM_START`, which "Show the alarm's start" uses too). An
  alarm with no event recorded inside the span (one that began before it and
  ended after) is not marked, and a span with more than 2000 alarms marks the
  newest 2000 (`MAX_HISTORY`).
- **Done, to be tried: an open alarm's traces grow, live** (the idea of
  `feat/alarm-capture`, over the recorder). With an alarm open and the time
  live, the alarm view's frequencies (and the oscillation dashboard's traces)
  run from a minute before the alarm to now: what the live window no longer
  holds read from `frames` (one `history` read of 2000 points, so an hour
  comes back as 1.8 s buckets), the live window's 30 s after it at full rate,
  appended as it arrives (`useAlarmWindow`, joined by `alarmWindow.ts`, unit
  tested). The recorded part is read again every 10 s while the alarm lasts,
  well inside the live window's 30 s, which is what covers the recorder's lag;
  where both have a time, live wins, and a stretch neither has is drawn as a
  gap. Once the alarm is over the window settles a minute past its end. With
  no `frames` recorder the chart says so and shows the live 30 s. The
  playhead stays for the detail: "Show details".
- **Open, from trying it:** reading the past at Nordic44's size is
  unmeasured beyond the overview: 15 h of 43 stations' frequency takes about
  5 s to thin, on a laptop. Playwright covers reaching the past and moving
  the playhead (`grid-monitor.spec.ts`), not what is read there (CI's stack
  records no frames). Nothing marks the simulation's events or operators'
  actions on the band yet, only alarms.
- `MonitorTime` gets `past`. The providers read a window from the recorder (the
  recent tier) or a history source (frames). This side gives one endpoint per
  provider that takes `start`/`end`.
- The alarm view becomes the alarm's dashboard at a past time. The capture store
  is not carried over (step 2 above), so nothing has to be retired.
- **A provider fetches a window, to start with.** This is a trial, not a
  decision: it is tried on the time window and islanding first, and may change
  (to a socket that plays the past, or something in between) once it has been
  used. What follows is the first version to try.
- **The frames are what is large; the results and alarms are not.** At 50
  frames/s an hour is 180,000 frames: about 5 million values on the sample grid
  (28 channels, over 100 MB as JSON), and roughly ten times that on Nordic44.
  A module's results are about one a second (the mode bank's size is still to
  be measured).
- **So the frames endpoint thins what it returns.** It takes `start`, `end`,
  `channels` and `points` (about the chart's width). When `(end − start) × 50 ≤
  points` it returns every frame; otherwise the min and max of each time bucket,
  so a spike stays visible. The recorder keeps a frame as `ts` and `vals
  DOUBLE[]`, so DuckDB picks the channels and buckets them in one query and only
  the thinned rows leave it. A reply over a fixed number of values is refused
  (413), so a mistake is loud. An hour of 10 channels at 2,000 points is then
  about 40,000 numbers.
- **The alarm view makes two fetches:** an overview of the whole alarm,
  thinned, once; and a 30 s window at full rate around the playhead (1,500
  samples, as live), fetched again when the playhead moves, with its neighbours
  fetched ahead if scrubbing needs it. Zooming is a narrower fetch, which
  reaches full rate when the window is short enough.
- **Two limits.** Only the recorder can thin today: a `remote-history` source of
  frames needs a cap on the window, or the stored overview of ADR-019, until the
  remote data contract has min/max decimation (step 6). And the grid monitor
  records no frames by default (`docker-compose.recording.yml` opts in), so a
  past time needs a source of frames configured; without one the monitor offers
  none.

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
