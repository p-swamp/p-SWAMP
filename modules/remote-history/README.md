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

| Setting | Default | Description |
|---|---|---|
| `url` | required | Base URL of the service, `http://remote-data:8100` |
| `timeout` | `30` | Seconds to wait for an answer to start, and for the messages of each timestamp |
| `coverage_timeout` | `10` | Seconds to wait for the coverage, which a seek and a switch to this source wait on |
| `page` | `30000` | Timestamp records per query (not phasor rows); a full page is followed by the next |
| `format` | `msgpack` | What to ask the service to stream: `msgpack` (length-prefixed MessagePack) or `json` (NDJSON). See "Wire format" |
| `workers` | `0` | The most worker processes that read, decode and map the streams to PMU columns, shared by every stream of the server; `0` does it in the server's process. See "Several streams" |
| `gap` | `1` | Seconds without frames that the player crosses at once and reports (every playable source has it) |

`coverage` is `GET /v1/coverage` and returns a `TimeRange` (or `None`);
`read` is `POST /v1/phasors`, whose answer is read a message
at a time, so closing the stream early (a seek) closes the connection, which is
the service's cue to stop. Each record holds every phasor of every station at one
timestamp, as parallel arrays, and records are ordered by timestamp; each becomes one
`PmuFrame`, and a record earlier than the one before it fails the stream. Frames carry the history's own rate as `data_rate`, measured once, by the first read, and
kept for the source's life, so every frame of every read (a seek included) has the same one.
The measure is a small query from the start of the history, closed after its first five
timestamps; the rate is the closest spacing of them (so an outage among them does not slow it),
to three significant figures. A history with fewer than two timestamps has none, and gets the
contract's 50 Hz; the next read measures again. Each phasor row of a record (one voltage or one
current of one phase at one station) contributes four columns, labelled with the row's `station`
ID (`"NO 12345"`, as the service wrote it):

| Measurement | Channel | Unit | From |
|---|---|---|---|
| `f` | `f` | Hz | the row's `freq` |
| `df` | `df` | Hz/s | the row's `rocof` |
| `V_Magnitude` (`voltage` true) or `I_Magnitude` (false) | the row's `phasor` (`420_Ba1_U_L1`) | kV for a voltage, A for a current | `mag`, which the service sends in volts (phase to neutral) or amps |
| `V_Angle` or `I_Angle`, as the magnitude | as the magnitude | deg | `ang` |

Nothing is summarised: every phasor reaches the frame, so a station with a voltage and a current
on each of three phases has six groups of four columns, and a frame of a hundred stations has 2400.
A station's `f` and `df` repeat in each of its rows.

The service is trusted: a message is decoded by `msgspec` straight into the fields the source
uses, with no pydantic model per record (the largest cost of reading). `msgspec` checks the
types of those fields, ignores the others, and does not check what they mean, except that
every array of a record must have the `len` it declares. A message that
lacks a field the source uses, has one of the wrong type (a `null` among the numbers is one),
has arrays of different lengths, or has an unknown `kind` fails the stream naming the request
and the message.

A page is `page` timestamp records, however many phasor rows each holds. A full page is followed by a query from one
microsecond after its last record, so a gap of weeks costs one query. A paused
replay reads nothing and is not timed out.

## Wire format

The service streams its answer as NDJSON, which every service speaks, or as MessagePack: each
message is a 4-byte big-endian length and then one MessagePack map with the JSON object's keys
(`doc/remote-data-integration-contract.md`, "Formats"). The source asks for MessagePack by default
(`REMOTE_FORMAT=msgpack`, the header `Accept: application/x-msgpack, application/x-ndjson;q=0.5`),
since it is half the bytes and cheaper to decode: for a record of a hundred stations (three phase
rows each), 20.6 kB against 41.2 kB, and 0.065 ms to decode against 0.102 ms. `REMOTE_FORMAT=json`
asks for NDJSON only.

What the service sent is in its `Content-Type`, and the source reads that, whatever it asked for.
A service that has no MessagePack ignores `Accept` and answers NDJSON, so it needs no change and
works with the default. The request body is JSON either way.

## Several streams

Reading a stream is CPU: decoding the messages and mapping each phasor row to its columns is
milliseconds of Python per frame for a hundred stations, and a process runs one core's worth of
it however many threads it has, so one process serves a few streams at 50 Hz. With
`REMOTE_WORKERS=N` the reading, decoding and mapping of each stream is done by one of at most
`N` worker processes (`worker.py`, as the live simulation has its engine process), shared by
every stream of the server, each started when a stream finds the others busy. A worker sends up
one small message per frame (its time and its values, and the labels of its columns only when they
change: a frame's labels are most of its size), and the
server only builds the `PmuFrame`, from one `PmuHeader` that serves every frame of a layout.

A worker may be at most 256 frames ahead of what the server has taken, so a paused replay leaves
the connection unread and the service waiting as before, and a seek closes the connection at
once. The work is moved, not saved: the workers need as many cores as the streams cost, which a
container has to have available, not only the server's own. A worker that dies fails its streams
with an error; the next read starts another. Not with `http_client`, which cannot cross into a process.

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
synthetic records at each timestamp held by a history source,
`sample-replay` by default (`REMOTE_DATA_STUB_SOURCE=name:entry-point`).
Its 43 stations are those where the PMUs of the default grid (`grids/nordic44`) measure frequency and
voltage, named as the live simulation names them (`OSLO_300`; `STATIONS` in `app.py`), so the grid
monitor draws a replay of it on the map. With another grid loaded the names match nothing on it. The
values are not simulated: each station's are a copy of one of two base stations', alternately, its
voltages scaled to its level.
Each station's records are built once, at start, for 50 instants of a second, and a
frame takes the one of its place in its second: the values repeat every second, and
serving a frame builds no model (`RecordTable`), so the stub keeps up with many clients.
Compose and k8s run it with `history:synthetic-history`: a year with outages, as
a long-term store would hold. The source's cadence and outages are preserved;
the stub never generates records inside a gap. It sends one record per timestamp,
holding three phase rows for every station, as MessagePack when the client's `Accept` header
prefers it and as NDJSON otherwise.

## Tests

`uv run pswamp test module remote-history` (also part of `uv run pswamp test server`).
