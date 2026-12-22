# recorder

`pswamp-recorder`, package `pswamp_modules.recorder`, class `Recorder`,
entry point `recorder` (group `pswamp.modules`).

Records the messages of a live source to disk (`PmuFrame` by default, any other
recordable message by `MESSAGES`), and plays the frames back as a history source:
paced, seekable, with the player's usual controls. One class,
`Recorder(Playable, SourceModule)`: a source that also has an input.

| | Message | Topic | Defined in |
|---|---|---|---|
| Reads | what `MESSAGES` names (default `PmuFrame`), from the live source named by `FEED` or, for a module's output, from its run's transport | `pmu.frame`, `scada.scan`, ... | `pswamp_models` |
| Emits | `PmuFrame` (what it holds, when played back) | `pmu.frame` | `pswamp_models.pmu` |

## What can be recorded

A message is recordable when its class says `recordable = True` (a producer's
decision, in `pswamp_models`; inherited, so every module result is).
`pswamp_models.common.recordable_models()` lists them by topic. `MESSAGES` is a
comma separated list of topics or class names; an unknown one is an error that
names the valid topics. The live source's own messages (`ScadaScan`, `SimEvent`,
`CimEdits`) come from its shared run; a module's output (a result, an alarm)
comes from a transport subscription under that run's key, so a module in a
worker is recorded as well. Replay puts frames back on the run; the others are
read from a script: `recorder.read_messages(start, end, topics)`, in time order.
A recorder that keeps no frames has nothing to replay, so it is not `switchable`:
a player does not offer it (`SourceSet.sources` leaves it out), and a switch to it
is refused. A recorder of frames can say the same with `PLAYER=false`: the grid
monitor's `frames` is read for the monitor's past, beside the recorded results,
and never replayed, since a replay's modules need not say what `results` holds
for the same time.

## Tables

Segments are plain DuckDB files, so they can be queried from the DuckDB CLI or a
notebook. Each recordable message but the frame has a table of its own, derived
from its model, `t_<topic with _ for .>`:

- `ts` is the message's `timestamp`, or its arrival when it has none (a
  `ScadaScan`); `arrived` is always the arrival. Rows are written in `ts` order,
  so a time range reads few row groups;
- one column per field except `version`: `datetime` as `TIMESTAMP` (UTC), `float`
  `DOUBLE`, `int` `BIGINT`, `bool`, `str` and enums `VARCHAR`, `list[X]` `X[]`, a
  nested model `STRUCT(...)`, anything else (a `dict`, a union) `JSON`. A result's
  body is the `result` struct: `SELECT ts, "result".f_mean FROM t_frame_stats_result`;
- `meta(topic, tbl, version, signature)` says what wrote the segment. A model that
  has changed since still reads it (a new field takes its default), and a row that
  no longer validates is skipped with a warning.

## How it records

The shared run of the live source named by `FEED` hands the recorder every
frame it publishes (`PipelineRun._tapes` in `pswamp_core.pipeline`); a client's
run never does. The recorder keeps them under `DIR/<source name>/` as DuckDB
files, one per **segment**:

- a segment holds frames of one layout under one grid (`PmuHeader.header_id` and
  `cimReferenceId`); a new layout or grid, a restart of the stream (`reset`), or
  `ROLL_HOURS` of frames starts a new one. A segment is always a new file: a stream
  that starts again at the same instant gets a `_1` suffix rather than appending to
  the old one. A read plays the segments in the order of their names, one after the
  other, so segments from overlapping spans of time are not interleaved (a segment is
  one run): time may step back at the boundary, and `coverage` spans all of them;
- `pmu(ts, mRID, layout, vals DOUBLE[])` holds the frames, `layouts` each header once (see "Tables" for the rest);
- frames are buffered and written every `FLUSH_SECONDS`, on `teardown`, and by the
  run after that long without a frame, so a quiet feed does not hold them in memory.
  A crash loses at most that much. A write is one transaction;
- a write the disk refuses is logged and retried at the next flush. Meanwhile at most
  100 000 frames are held (the oldest are dropped past it), and the run's queue for
  the recorder holds 10 000 messages (the newest are dropped past it);
- a segment last written more than `MAX_AGE_DAYS` ago is deleted, and then, over
  `MAX_BYTES` (write-ahead logs counted), the segment written longest ago, until the
  folder fits; never the open one, so a single open segment can exceed `MAX_BYTES` until
  it rolls. A segment goes whole, so data is kept between `MAX_AGE_DAYS` and that plus
  `ROLL_HOURS`. Age is also swept, at most once a minute, while nothing is written.

A connection is opened per write and per read, so a reader never meets a
writer's open file. `coverage` and `read` span every segment, in time order.

A read opens only the segments its window overlaps. What each segment holds (each
table's first and last instant, the frames' layouts) is read once per version of its
file, by its modification time and size, and kept for the process, shared by every
reader of the folder; the newest segment, which may still grow, is asked whenever the
window reaches past its first instant. Opening a segment costs about as much as reading
a few seconds of it (~14 ms on Nordic44's), and a folder holds days of them.

**Settings** (`{SOURCE}_{SETTING}`, `RECORDED_DIR` for a source named `recorded`):

| Setting | Meaning | Default |
|---|---|---|
| `DIR` | The folder recordings are kept in (required) | |
| `MESSAGES` | The messages it keeps, by topic or class name | `PmuFrame` |
| `FEED` | The live source it records; unset, it only plays back | |
| `ROLL_HOURS` | Hours of frames after which a new segment starts | 6 |
| `FLUSH_SECONDS` | Seconds between writes to disk | 1 |
| `MAX_BYTES` | Bytes kept | 5 GiB |
| `MAX_AGE_DAYS` | Days a segment is kept after it was last written (0: no age limit) | 0 |
| `PLAYER` | Whether a player may switch to it, when it keeps frames | true |

## In a pipeline

It is opt-in, because it needs a place to write. Name it like any source, in
`PMU_TEST_STREAMER_SOURCES` (`recorded:recorder`), with its settings.
`docker-compose.recording.yml` does that, and mounts the volume (ADR-018):

    docker compose -f docker-compose.yml -f docker-compose.recording.yml up --build

It is not in `pipelines/pmu-test-streamer.toml`: `DIR` is required, so every
default run would fail without it.

## Records, not frames

A recorder need not keep frames. One whose `MESSAGES` names only records (the
alarms, `AlarmEvent`, and module results) has nothing to play (`coverage` is
`None`), and is read with `read_messages`. Its records are kept by their own
retention: a run feeds any number of recorders, each with its own `MESSAGES`,
folder and limits, so records kept for a year and frames kept for a day are two
recorders on one feed, not one table each with an age of its own (ADR-019):

    RECORDS_FEED=rtsim
    RECORDS_MESSAGES=alarm.event,islanding.detection.result
    RECORDS_MAX_AGE_DAYS=365
    RECORDS_ROLL_HOURS=24

`read_messages(since, topics=["alarm.event"])` gives a restarted server the alarms
since a cutoff.

## A window for a chart

`read_envelope(start, end, columns, points)` reads some columns of the frames
over a window, at most `points` long, whatever the window: every frame when the
window holds no more than `points` of them, otherwise the least and the greatest
value of each of `points` equal buckets, so a spike stays visible. A column is
named by its labels, `(station, channel, measurement)`, since a new layout moves
its index. DuckDB picks the columns out of `vals` and folds the buckets as it
reads, so no frame is built: what the grid monitor's past window
(`GET /api/time-window/history`) is read with. NaN and missing values count for
neither extreme.

## From a script

    uv run python modules/recorder/examples/record_and_replay.py [folder]

`run(frame)` records, `flush()` writes, `read(start, end)` plays back a
half-open range: no server, no event loop.

## Not in v1

Replaying messages other than frames onto a run, a recordings page, an age limit per topic.

## Grids

A frame keeps the `cimReferenceId` it was recorded under (enrichment never
overwrites one). When a run plays a recording made under another grid than its
own, `Playable` reports it once on the error tray and plays on. A new grid in
the middle of a recording starts a new segment.

## Tests

`uv run pswamp test module recorder` (also part of `uv run pswamp test server`).
It passes `pswamp_core.testing.SourceConformance`. The hook in the core is
tested in `core/tests/test_pipeline_recording.py`, and the whole path with the
real live source in `app/server-python/tests/test_recorder_pipeline.py`.
