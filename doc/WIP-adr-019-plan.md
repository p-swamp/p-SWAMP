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

**5. The shell's past time.** Done, to be tried (begun on `feat/adr-019-grid-monitor-records`); CI's e2e job records frames, so the spec for it runs there.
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
  the past with no change of their own. The player's bar shows, in the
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
  folds from scratch per playhead; measured on Nordic44 below, and the
  oscillations read only what the folds keep: the last mode bank result and
  the N4SID estimates of its horizon.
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
- **Done: reading the past, measured at Nordic44's size** (486 columns, 43
  frequencies; 14 frame segments of up to 470 MB and 29 result segments, from
  `docker-compose.recording.yml`; median of three warm reads, an hour's reads
  over a recorded 40 minutes; bytes on the wire gzipped):

  | Read | Before | After | Reply, wire |
  |---|---|---|---|
  | slider band, 15 min, 43 f, 600 points | 1390 ms | 250 ms | 507 KB, 120 KB |
  | slider band, 1 h, 43 f, 600 points | 1980 ms | 460 ms | 288 KB, 70 KB |
  | alarm window, 1 h, 8 f, 2000 points | 870 ms | 260 ms | 134 KB, 34 KB |
  | alarm window, 1 h, 43 f, 2000 points | 1760 ms | 350 ms | 675 KB, 165 KB |
  | playhead window, 30 s, 43 f, full rate | 680 ms | 100 ms | 646 KB, 136 KB |
  | `islanding/past` | 1100 ms | 80 ms | 1 KB |
  | `line-outage/past` (an hour of 5 Hz results) | 910 ms | 180 ms | 1 KB |
  | `oscillations/past` | 3040 ms | 190 ms | 16 KB, 4 KB |
  | `phasors/past` | 1440 ms | 190 ms | 4 KB |

  What was slow, and what changed:
  - **Every read opened every segment** (~14 ms each), `read_envelope` twice,
    whatever its window: the floor was ~650 ms. The store now keeps an index
    of each segment (each table's first and last instant, the layouts), read
    once per version of its file (modification time and size) and shared by
    every reader of the folder, since `history_source` builds a reader per
    request. A read opens only the segments its window overlaps, once. The
    newest is asked whenever the window reaches past its first instant, since
    it may have grown since it was indexed.
  - **The thinned query picked each value out of `vals` four times** (`min`
    and `max`, each `FILTER (WHERE NOT isnan(...))`): an hour of 43
    frequencies took 900 ms in DuckDB. Each column is now picked once in a
    subquery, a NaN as NULL: 170 ms. The floor is reading the arrays (one
    column alone: 115 ms).
  - **Decoding a result went through `typing` for every value** of every row
    (2 million `get_origin` calls for ten minutes of mode bank results). Each
    field's decoder is now made once per codec, and a number, or a list or a
    struct of numbers, is handed to pydantic as DuckDB gives it.
  - **The oscillations folded ten minutes of results**, of which the fold
    keeps the last mode bank result and the estimates of its horizon. It now
    reads those: the bank's last result of the 30 s before (else of the ten
    minutes), then the estimates of its horizon plus 30 s.
  - **Replies were not compressed.** `server.py` adds `GZipMiddleware` above
    4 KiB, at level 5 (Starlette's 9 took 110 ms on a 520 KB reply, for 2 %
    less than level 5's 6 ms). The sockets are not touched.

  A growing slider span (an open alarm) reads its band again every 10 s:
  about 120 KB each on Nordic44 at its widest, which is acceptable; folding
  the band across channels on the server would make it a fortieth of that,
  if it ever matters.
- **Done: a Playwright spec for the past** (`e2e/grid-monitor-past.spec.ts`):
  `?time=past&at=` and the frequency dock reading the recording, the time
  bar's steps and back to live, the slider's band and its keyboard and
  pointer moves, the islanding dashboard and the phasors at a past time, and
  an open alarm's traces (recorded, then live) and "Show details" (on the
  sample grid, which it splits). It skips every test without a `frames`
  recorder. Run it with the overlay: `E2E_RECORDING=1 uv run pswamp test
  playwright` (below). It found that "Show
  details" on an alarm raised less than 20 s ago put the playhead in the
  future; it is now never past now.
- **Done: CI's e2e job records**, so the spec runs there. The job's stack is
  started by `e2e/playwright.config.ts` (`webServer`), and `E2E_RECORDING=1`
  there adds `-f docker-compose.recording.yml` to its `docker compose up
  --build`; the `playwright-e2e` job sets it beside `PSWAMP_CIM_PATH`. The
  overlay now keeps compose's remote history among the
  grid monitor's sources (it dropped it, which would have skipped
  `grid-monitor-replay.spec.ts`), and its named volume is the runner's,
  thrown away with it. The cost is the recorders' disk writes in the job, and
  on a stack just started up to 40 s for the spec, which waits until a whole
  window is recorded.
- **Done: a seek in the player fills the window.** A replay's feed started
  over empty at a seek, a step back or a loop, so the frequencies grew from one
  point, where the past time's slider shows 30 s at once. The feed now reads
  the 30 s before the stream's first frame from a reader of the history of its
  own, off the loop. The frames played meanwhile are held out of the window
  until it is back (at most a second, `HOLD_SECONDS`; a slower read shows what
  is played and puts the seconds before it in when they come), so a view is
  sent the whole window and not one point first: on the `frames` recorder,
  about 0.1 s after the seek (measured before the player stopped offering it,
  below; the remote history is what it replays now, untimed). The modules are not given it: they start where
  the replay does.
- **Done: the player does not offer the live grid's `frames`.** Replaying it
  ran the modules again over the frames, and showed results that need not
  match what `results` holds for the same time, beside the past time that
  reads `results`. Every playable history has a `PLAYER` setting (true by
  default, `Playable`); `docker-compose.recording.yml` sets
  `FRAMES_PLAYER=false`, so `frames` is fed and read but not offered, and a
  switch to it is refused. The player is left with the remote history, for
  exploring.
- **Done: the past is read alike from any store.** A recorder (DuckDB) and a
  remote history (ClickHouse, behind the remote data contract) are both
  history sources, and the past now treats them so:
  - every history answers `read_envelope` (`pswamp_core.envelope`): the base
    thins `read` in Python, the recorder overrides it with DuckDB, and a test
    holds the two to the same answer. `GET /api/time-window/history` no
    longer answers 501 for a source that cannot thin;
  - the pipeline file's `[past]` names the sources that hold the past's
    `records`, `results` and `frames`, and `GRID_MONITOR_PAST_<PART>`
    overrides one, checked when the file loads (a history; one that reads
    messages back for `records` and `results`). The recording overlay names
    its recorder (`GRID_MONITOR_PAST_FRAMES=frames`); a ClickHouse deployment
    names its remote history. The `FRAMES` name in the server is gone;
  - what still differs is who writes (p-SWAMP feeds a recorder; someone else
    fills ClickHouse) and speed: thinning a long span in Python reads every
    frame, until the remote data contract thins (step 6).
- **Done, to be tried: one bar for looking back.** The past time's bar
  (`MonitorTimeBar`, above the docks) and the player's (under the map) were
  two. The player's bar now shows the past time too (`player/RecordedTime.tsx`):
  a Recorded badge, the instant, its steps and back to live in place of a
  replay's transport, and the slider over the open alarm's span in place of
  its timeline. A focused route's bar has no slider (it mounts no alarms).
- **Done, to be tried: the experiment's time navigation, in the player's
  bar.** Ported from `experiment/time-navigation-with-alarm-window` onto the
  past as it reads now (any store, `[past]`): the coverage of the past's
  frames (`GET /api/time-window/coverage`); the slider zoomed from 5 minutes
  to a day, the alarm's span, or everything covered, and panned; alarms
  marked on the band, each opening its alarm; the line outages and the open
  alarm's start, end and actions marked, stepped through and named (`GET
  /api/line-outage/events`); a typed time, and a History button from live;
  the band split at gaps. The span logic is the experiment's (`overview.ts`,
  `useTimeline`), which replaced the one that followed only the open alarm.
- **Done, to be tried: one navigator over both.** A replay in the shell has
  the past's navigator in place of the player's timeline (`useNavigator.ts`:
  `usePastNavigator` and `useReplayNavigator`, one backend per role): the
  time typed in UTC, the steps, the skips between the replay's own events,
  and the slider, each a seek; the band read from the history by name (`GET
  /api/time-window/history?source=`). A history with no thinning of its own
  is read for at most 2 minutes at a time (413 past that): 15 minutes of
  the remote data stub took 48 s, and slowed a replay of it meanwhile. So a
  replay of the remote history has no band yet (the band says it is too
  long to draw) until step 6 thins the remote contract. The PMU test streamer keeps the player's `Timeline`.
- **Done: the alarm history has a view.** The Alarms dock has a History
  toggle (hidden on a replay, whose alarms are not recorded): the alarms of
  `GET /api/islanding/alarms/history`, a week at a time ("A week older"),
  dated in the viewer's time, read-only. Opening one is `?alarm=<uuid>` as
  ever: `IslandingData`'s `alarmOf` looks in the live list, then in the
  history (read when an open uuid is in neither), and a recorded alarm's
  details hide acknowledge, silence and annotate. The read lives in
  `islanding/useAlarmHistory.ts`, the lookup in `findAlarm.ts` (unit
  tested); `e2e/grid-monitor.spec.ts` opens a recorded alarm.
- **Found on the way: compose and k8s dropped `records` and `results`.**
  Their `GRID_MONITOR_SOURCES` replaced the file's sources with `rtsim` and
  `remote` alone, so the alarm list survived nothing and the history
  answered 404. Both now name every source of the file, and
  `test_pipeline_files.py` holds every deployment to it. The player does not
  offer a recorder that keeps no frames (`SourceModule.switchable`).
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
the contract. [Where the grid monitor's data comes from](WIP-historic-sources.md)
works this step out: which recorder or analysis serves each view, live and in the
past, with ClickHouse or the RTSim and its recorder; recomputing a module's results
later (its version and parameters recorded, its warm-up and kind of memory
declared); variants of a module over a past span; and whether the past is fetched
or played over the sockets.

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
- **Not in it:** `origin`, the shell's past time. (The client view came later; see step 5.)

## Alignment with the GUI

- `subject` round-trips through the recorder as `JSON`; a recorded alarm keeps it.
- No alarm record carries a dashboard slug. It is derived from `DASHBOARDS`, as
  the GUI stack does live.
- A dashboard reads only through the shell's providers, so step 5 changes
  providers, not dashboards.
