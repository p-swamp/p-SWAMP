# remote-history

`pswamp-remote-history`, package `pswamp_modules.remote_history`, class
`RemoteHistory`, entry point `remote-history` (group `pswamp.modules`).

A **source**: it has no inputs, it produces. A *history* served by a remote data
service: the deployment runs a small REST service in front of whatever store
holds its history, and this source speaks the contract
(`doc/remote-data-integration-contract.md`) and knows nothing of the store. It
is *playable*: the player controls apply, with the connection as the pacing.

| | Message | Topic | Defined in |
|---|---|---|---|
| Reads | nothing | | |
| Emits | `PmuFrame` (the primary, paced stream) | `pmu.frame` | `pswamp_models.pmu` |
| Accepts | `PlayCommand`, `PauseCommand`, `StepCommand`, `SeekCommand`, `SpeedCommand` | | `pswamp_models.player` |

**Settings** (a deployment sets `{SOURCE}_{SETTING}`, `REMOTE_URL` for a source
named `remote`; a script passes keywords):

| Setting | | |
|---|---|---|
| `url` | required | Base URL of the service, `http://remote-data:8100` |
| `timeout` | `30` | Seconds to wait for an answer to start, and for the lines of each timestamp |
| `coverage_timeout` | `10` | Seconds to wait for the coverage, which a seek and a switch to this source wait on |
| `page` | `30000` | Records per query; a full page is followed by the next |
| `workers` | `0` | The most worker processes that read, decode and summarise the streams, shared by every stream of the server; `0` does it in the server's process. See "Several streams" |
| `gap` | `1` | Seconds without frames that the player crosses at once and reports (every playable source has it) |

`coverage` is `GET /v1/coverage` and returns a `TimeRange` (or `None`);
`read` is `POST /v1/queries`, whose NDJSON answer is read a line
at a time, so closing the stream early (a seek) closes the connection, which is
the service's cue to stop. Each record describes one station at one timestamp,
ordered by timestamp then station. Consecutive records with equal `msg.ts` are
combined into one `PmuFrame`; the last group is emitted on the terminal `end`
line. Frames carry the history's own rate as `data_rate`, measured once, by the first read, and
kept for the source's life, so every frame of every read (a seek included) has the same one.
The measure is a small query from the start of the history, closed after its first five
timestamps; the rate is the closest spacing of them (so an outage among them does not slow it),
to three significant figures. A history with fewer than two timestamps has none, and gets the
contract's 50 Hz; the next read measures again. Station IDs are the labels. Each station
contributes six columns, computed here from its record; the individual phasors
are not passed on:

| Measurement | Unit | From |
|---|---|---|
| `f`, `df` | Hz, Hz/s | the record's `frequency` and `rocof` |
| `P`, `Q` | MW, Mvar | what passes the station: for each feeder (the current phasors of one station, level and bank whose names differ only by phase), `P = V·I·cos(a)` and `Q = V·I·sin(a)` with the voltage of the same station, level and phase and `a` the voltage angle minus the current angle, summed over the phases. The station's value is the larger of the feeders' positive and negative sums, so the direction the current is counted in does not matter. Voltage is phase to neutral. Empty without a feeder |
| `v_dev` | % | the voltage magnitude furthest from the nominal `kv/√3` of its level, signed |
| `VUF` | % | voltage unbalance factor: negative-sequence over positive-sequence voltage; the worst of the levels with all three phases |

The sequences assume the usual rotation: L2 lags L1 by 120°, L3 leads it by 120°.
The service filters out `Pos` phasors. A `null` frequency or ROCOF is passed on
as a missing value.
A phasor with magnitude 0 or `null` is taken as missing and left out of every column.
A `null` angle excludes the phase from power and unbalance, but its magnitude still
contributes to voltage deviation.

The service is trusted: a line is decoded by `msgspec` straight into the fields the source
uses, with no pydantic model per record (the largest cost of reading). `msgspec` checks the
types of those fields, ignores the others, and does not check what they mean. A line that
lacks a field the source uses, has one of the wrong type, or has an unknown `kind` fails the
stream naming the request and the line.

A page includes every station at its final timestamp, even if this exceeds
`page`. A full page is followed by a query from one
microsecond after its last record, so a gap of weeks costs one query. A paused
replay reads nothing and is not timed out.

## Several streams

Reading a stream is CPU: decoding the lines and summarising each station's phasors is a few
milliseconds of Python per frame for a hundred stations, and a process runs one core's worth of
it however many threads it has, so one process serves a few streams at 50 Hz. With
`REMOTE_WORKERS=N` the reading, decoding and summarising of each stream is done by one of at most
`N` worker processes (`worker.py`, as the live simulation has its engine process), shared by
every stream of the server, each started when a stream finds the others busy. A worker sends up
one small message per frame (its time, its stations' ids and their values), and the server only
builds the `PmuFrame`: about 0.8 ms of the server's CPU per frame of 122 stations, where reading it
there costs 3 ms for one feeder per station and several times that for many.

A worker may be at most 256 frames ahead of what the server has taken, so a paused replay leaves
the connection unread and the service waiting as before, and a seek closes the connection at
once. The work is moved, not saved: the workers need as many cores as the streams cost (a stream
of 122 stations at 50 Hz with 2-14 feeders each is a core's third or more), which a container
has to have available, not only the server's own. A worker that dies fails its streams with an
error; the next read starts another. Not with `http_client`, which cannot cross into a process.

## From a script

The source is written as async code (the data is remote); the synchronous
`read` and `coverage` drive it on a private event loop, so no `asyncio` in your
code. Inside a running loop (a notebook), use `aread` and `acoverage`.

```python
from pswamp_modules.remote_history import RemoteHistory

source = RemoteHistory(url="http://remote-data:8100")
print(source.coverage())
frames = list(source.read(start, end))
```

An `httpx` client is made per call (one `read`, all its pages) and closed at
its end, so the source holds no connection between reads.

## Examples

`examples/read_remote.py` reads a range from a service given by `--url`, defaulting to
`REMOTE_URL`:

    uv run python modules/remote-history/examples/read_remote.py --url http://127.0.0.1:8100

The remote data stub (`examples/remote_data_stub/`, `python -m remote_data_stub` with
`examples/` on the `PYTHONPATH`) is a service to try it against: it serves
synthetic stations (122: two, and relabelled copies of them) at each timestamp held by a history source,
`sample-replay` by default (`REMOTE_DATA_STUB_SOURCE=name:entry-point`).
Each station's records are built once, at start, for 50 instants of a second, and a
frame takes the one of its place in its second: the values repeat every second, and
serving a frame builds no model (`RecordTable`), so the stub keeps up with many clients.
Compose and k8s run it with `history:synthetic-history`: a year with outages, as
a long-term store would hold. The source's cadence and outages are preserved;
the stub never generates records inside a gap. It yields the NDJSON lines for all stations at a
timestamp together, without changing the one-record-per-line format.

## Tests

`uv run pswamp test module remote-history` (also part of `uv run pswamp test server`).
