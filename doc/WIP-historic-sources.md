# Where the grid monitor's data comes from, live and in the past

The grid monitor shows three kinds of data: PMU frames, events (alarms and what
operators did with them), and the modules' results. This page says where each
comes from, live and when looking back, in two deployments:

- **ClickHouse**: real PMUs, whose frames a ClickHouse service keeps, read
  live through an adapter and in the past through `remote-history`
  ([remote data integration contract](remote-data-integration-contract.md)).
- **RTSim + recorder**: the live grid simulation (`rtsim`), whose frames
  p-SWAMP keeps itself, in a recorder (`frames`, ADR-018).

Events and results are p-SWAMP's own in both, kept in recorders (ADR-019).
Only the source of frames differs.

## The table

|                              | ClickHouse            |             |                    | RTSim + recorder |             |                    |
| :--------------------------- | :-------------------- | :---------- | :----------------- | :--------------- | :---------- | :----------------- |
|                              | **PMU**               | **Events**  | **Modules**        | **PMU**          | **Events**  | **Modules**        |
| Live                         | ClickHouse RT adapter | Live events | Live modules       | RTSim            | Live events | Live modules       |
| Alarm view, recent alarm     | ClickHouse            | Rec(events) | Rec(alarm_results) | Rec(frames)      | Rec(events) | Rec(alarm_results) |
| Alarm view, old alarm        | ClickHouse            | Rec(events) | Rec(alarm_results) | Rec(frames)      | Rec(events) | Rec(alarm_results) |
| Historic, recent             | ClickHouse            | Rec(events) | Rec(results)       | Rec(frames)      | Rec(events) | Rec(results)       |
| Historic, old                | ClickHouse            | Rec(events) | Analysis(modules)  | Rec(frames)      | Rec(events) | Analysis(modules)  |

- **Rec(x)**: a recorder of the live run, read as it was recorded.
- **Analysis(modules)**: the modules run again over the frames of a span, after
  the fact (below). Not the player: a player's replay is paced, one browser's,
  and recorded by nothing.
- An old alarm can be recomputed as well (Analysis), next to what was recorded,
  to compare the two or to try another version of the module (below). What the
  alarm view shows by default is what was recorded: the evidence the alarm was
  raised on.

**Recent and old are decided by what is recorded, not by a fixed age.** A read
of a past time takes the recorded results where the recorder holds them, and
falls back to an analysis where it does not: past the recorder's retention, or
in a gap (the server was down, the module was added later).

## Retention

| Recorder           | Retention | Why                                                                             |
| :----------------- | :-------- | :------------------------------------------------------------------------------ |
| Rec(events)        | longest   | An old alarm has to be found before it can be opened.                           |
| Rec(alarm_results) | long      | The evidence each alarm was raised on. A few minutes per alarm: cheap.          |
| Rec(frames)        | long      | An analysis of an old span needs the frames. Not needed with ClickHouse.        |
| Rec(results)       | short     | Every result of every module: what makes a recent past cheap to show.           |

Frames must outlive results, because "old" means analysing the frames again.
In the RTSim deployment that makes the largest data the longest kept (on
Nordic44, a `frames` segment reaches about 470 MB an hour, where the results
are about one a second per module): that is the cost of keeping p-SWAMP's own
frames. With ClickHouse, ClickHouse is the long store of frames.

**Rec(alarm_results) is not Rec(results) with another age.** A recorder deletes
whole segments by age, so one recorder has one retention. Keeping only the
results around alarms needs a recorder that buffers the minutes before each
alarm and writes them once the alarm is raised (what `feat/alarm-capture`'s
capture store did, before ADR-019 retired it). That is a new feature of the
recorder, or a recorder of its own.

## Recomputing a module's results later

An analysis should reproduce what the live modules said, closely enough to
compare. That needs three things recorded or declared.

### 1. What each module instance was

Recorded once per instance when it starts, rather than on every alarm or
result, which already point at their instance (`AlarmEvent.app.uuid`):

- the module's distribution and its version (the entry point names the
  distribution; `pswamp modules list` shows it);
- the image's `GIT_SHA`, which also pins the libraries (numpy, scipy) through
  the lock;
- its parameters: the constructor's arguments (`line-outage` keeps them as
  `self.parameters` already).

Parameters can change while a run goes on, by a sticky command
(`Command.sticky`): those commands are recorded as well, or each change is a
new record of the instance.

Running the exact old version needs its image. The practical case is the
current version with the recorded parameters, saying so when the versions
differ.

### 2. How much warm-up a module needs

Each module declares `warmup_s`, worked out from its own parameters:

| Module                | Warm-up                                               |
| :-------------------- | :---------------------------------------------------- |
| `islanding-detection` | `window_length_s`                                     |
| `line-outage`         | `window_s`                                            |
| `n4sid`               | `window_s` (20 s)                                     |
| `mode-bank`           | `horizon` (120 s) of estimates, each of 20 s of frames |

The core adds them up along the pipeline, which it already knows from each
module's inputs and outputs: the mode bank needs about 140 s of frames. An
analysis starts that long before its span.

### 3. What kind of memory a module has

| Memory                                                        | Example                                                     | Recomputed                                        |
| :------------------------------------------------------------ | :---------------------------------------------------------- | :------------------------------------------------ |
| **Window**: the output depends on the last *W* seconds only   | `line-outage`, `n4sid`, the islanding assessment             | exactly, after the warm-up, from the same frames  |
| **Fading**: the state converges                               | `mode-bank`'s clustering (a mode tentative, then confirmed) | similar after the warm-up: compared within a tolerance |
| **Unbounded**: the state never forgets                        | an alarm held until cleared, counters, learned baselines    | not from a window: needs a recorded snapshot      |

Each module declares its kind. An unbounded one can offer `snapshot()` and
`restore()`, its state recorded every so often beside its results, for an
analysis to start from.

An alarm's own state is unbounded even in a windowed module: whether an
assessment raises an alarm or continues one depends on whether one was active
before the warm-up. Either the alarm is made a function of the window (raised
whenever its condition holds), or the analysis starts from a snapshot.

### What else must match

- **When a module evaluates.** Modules evaluate every `1 / eval_freq` seconds of
  message time. Counted from the first frame, a warm-up that starts elsewhere
  evaluates at other instants; counted on multiples of the period, it does not.
  To check in each module.
- **The frames.** Live, frames can be dropped under load (`DROP_OLDEST`), a
  `Latest` join pairs what arrived last, and ClickHouse may fill in or revise
  data later. An analysis reads what is stored now; a difference there is a
  difference in input, not in the module.
- **The CIM graph.** None of the four modules reads it today, but a module that
  does (a state estimator) depends on the switch states at the time: the
  graph's version, or its `CimEdits`, belongs with what is recorded.

## The analysis run

What "Analysis(modules)" is:

- the pipeline's modules over the frames of a span, from its warm-up before it,
  as fast as they can go rather than paced;
- with the recorded parameters of the instance it recomputes, where there is
  one;
- its results and alarms recorded under an `origin` of their own (ADR-020's
  `AlarmEvent.origin`), so that they never mix with the live run's, and a
  second viewer of the span reads them rather than running it again;
- read by the past time's endpoints (`GET /api/<panel>/past`) as they read
  Rec(results), so the client never knows which it got. The URL names the
  source of frames when it is not the live grid's
  (`?time=past&source=remote&at=`).

This is step 6 of [the ADR-019 plan](WIP-adr-019-plan.md) ("older tier"). It
needs the recorder to be fed by a run that is not a live source's shared run
(`PipelineRun._tapes` only takes a live feed today), and, for ClickHouse, min/max
thinning in the remote data contract, so that a long span can be drawn
(`remote-history` has no `read_envelope`: `GET /api/time-window/history` answers
501).

## Variants: what a module with other parameters would have shown

An analysis with the recorded parameters recomputes. With other parameters
it is a **variant**: islanding detection with another `mean_threshold`, say,
and the islanding dashboard showing what it would have found over a past span.
It is the same machinery, with the parameters given rather than recorded:

- **A module declares its parameters**, typed, with their defaults and limits,
  as a source declares its settings. Today they are constructor arguments
  only (`IslandingDetectionModule(mean_threshold=...)`), and
  `islanding-detection` takes no command that sets one. Declared, the page can
  offer a form, and the server refuses a value out of range.
- **A variant is named by what it is**: the module, its version, and its
  parameters, hashed. Two viewers asking for the same variant of the same span
  share one analysis, and its results are read again rather than recomputed.
- **Only the varied module and what reads it run.** The core knows the
  pipeline: a variant of `mode-bank` reads the recorded N4SID estimates
  (`Rec(results)`) rather than running `n4sid` again, and a variant of `n4sid`
  runs the mode bank after it. Where the recorded upstream results are gone,
  they are recomputed too.
- **Its results and alarms are recorded under its own `origin`**, and kept
  briefly: they are a question someone asked, not a record. A variant's alarm
  never joins the alarm list, and is shown as the variant's.
- **The dashboard reads it as it reads the past**: the past time's endpoints
  take the variant (`?time=past&at=…&variant=<id>`), so a dashboard shows it
  with no change of its own. Asking for one is a command (a POST, `acts_on =
  "module"`); its progress comes down a socket, as any state does.
- **Compared with what was recorded**: the variant's alarms on the time bar
  beside the real ones, and on the dashboard what differs (islands grouped
  otherwise, an alarm raised earlier, later, or not at all). That comparison is
  what makes a variant useful for tuning a threshold.

The player's replay already has part of this shape: a browser's run of its own,
where a command to a module is not refused as it is on the live grid. A quick
version could set a parameter there. It would start cold at each seek and keep
nothing, so it suits a first look rather than a comparison.

**A recorded alarm becomes a test case.** Recomputed and compared with what was
recorded (its type, its times within a tolerance), it says "matches" or
"differs". The same answers "what would the new version of this module have
said about last month's alarms?" before an upgrade.

## Open question: fetched per playhead, or played over the sockets?

Today the past reaches a dashboard by two paths:

- **A replay** (the player on a history) runs in a run of the browser's own,
  its modules analysing the frames as live. A `GridFeed` follows that run and
  folds what it says (`folds.py`), and the panels' **sockets** send it: each
  endpoint builds its messages from `feed_for(client_id)`, so the client opens
  no other socket.
- **A past time** (`?time=past&at=`) is **fetched over HTTP**, once per
  playhead: `GET /api/<panel>/past?at=` (`usePastState`), folded from the
  recorded results by the same `folds.py` (`past.py`), and `GET
  /api/time-window/history` for the frames. The live sockets stay open beside
  it, for the alarm list and the modules' statuses.

The recorded results could instead come down the sockets: a history source
over `results`, `records` and a source of frames, playing their messages in
time order, in a browser's run with no modules in it. Its `GridFeed` would
fold them as it folds live, and the sockets would carry them unchanged. Today
the `Recorder` source plays `PmuFrame` only, and the player does not offer a
recorder that keeps no frames (`switchable`).

|                              | Fetched per playhead (now)                     | Played over the sockets                                       |
| :--------------------------- | :--------------------------------------------- | :------------------------------------------------------------ |
| Paths for state              | two: sockets for live and replay, HTTP for past | one, for live, replay, recorded and analysed alike           |
| Jumping to an instant        | cheap: one read, holding nothing               | a seek: the run starts over, and its feed catches up (backfill) |
| Playing forward, watching it | no                                             | yes, with the player's speed and steps                        |
| Server cost                  | nothing held between reads                     | a run per browser, under `GRID_MONITOR_MAX_RUNS`              |
| The folded state             | rebuilt by every read                          | built up as it plays                                          |

The analysis runs and variants above fit either way: their recorded output is
read by the past endpoints, or is one more history source to play.

The two can also go together: a fetch to jump, playing to watch. The player's
bar is now the one control for every way of looking back: one navigator
(`useNavigator.ts`) whose backend is the role, fetched for the live grid's
past, a seek of the player for a replay. Which of the two the recorded results
should take is still to be decided once the fetching has been tried (step 5 of
[the ADR-019 plan](WIP-adr-019-plan.md) calls it a trial).

## The player beside this

The player stays what it is on the branch: a browser replays a history in a run
of its own, the modules starting from where it plays, its alarms its own and
unrecorded. It is for exploring. What the monitor shows of the live grid's
past, and of a ClickHouse past, is always recorded results (live or from an
analysis) over a source of frames. So the grid monitor's player does not
offer the live grid's own `frames` recorder (`FRAMES_PLAYER=false`, in
`docker-compose.recording.yml`): replaying it would show results that need not
match what `results` holds for the same time.
