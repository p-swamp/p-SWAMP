# Remote data integration contract

**Status:** preliminary. It is implemented by the `RemoteHistory` source
(the `remote-history` project) and the stub in this repo. Security, limits and schema governance are still open (see
"Not settled yet").

**This document is the contract.** It is written in terms of HTTP alone, so a
service can be built on any stack.

## Summary

p-SWAMP reads a deployment's historical PMU data through a small REST service
that the deployment runs in front of its own store. The service answers two
requests:

- **coverage**: what time range it holds;
- **query**: the timestamp records in a range, at most `limit` of them, streamed back
  as the response body, one message per record, closed by one terminal message.

The connection that asks is the one that answers. Closing it cancels the
query. p-SWAMP never sees the store, its schema or its location.

```text
p-SWAMP (RemoteHistory)                    deployment
   |  GET  /v1/coverage                        |
   |  POST /v1/phasors                         |
   +------------------------------------------>| remote data service ──> any store
   |<------------------------------------------+
   |  200, NDJSON or MessagePack, streamed     |
   |       as the store reads                  |
```

In this repo:
- the client, a playable history source and a module project like any other
  (`pswamp-remote-history`, entry point `remote-history`):
  `modules/remote-history/src/pswamp_modules/remote_history/source.py`;
- the request and line models: `models/src/pswamp_models/remote_data/`;
- a stub service: `modules/remote-history/examples/remote_data_stub/`, generating
  two synthetic stations at a history source's timestamps, preserving its outages (selected by
  `REMOTE_DATA_STUB_SOURCE=name:entry-point`, `sample:sample-replay` by default).
  Run it with `modules/remote-history/examples` on the `PYTHONPATH`:
  `python -m remote_data_stub` (compose and k8s start it as `remote-data-stub`).

## Data

One model: `pmu.frame`, one instant of every channel in a stream, carrying its
channel layout (see "The record" below). Timestamps are ISO 8601 instants in
UTC (`Z`). Ranges are half-open: `[start, end)`.

## HTTP API

### Health

`GET /health/live` returns `200 {"status": "ok"}`.
`GET /health/ready` returns `200 {"status": "ok"}`.

### Coverage

`GET /v1/coverage`, `x-request-id: 9f1c….1` returns:

```json
{
  "start": "2026-01-01T00:00:00.05Z",
  "end": "2026-01-01T00:00:03.05Z",
  "stations": [
    {"id": "NO 12345", "name": "NO 12345 stasjon AB3"},
    {"id": "NO 54321", "name": "NO 54321 stasjon BA1"}
  ]
}
```

- `start` is the first record's timestamp.
- `end` is exclusive: where the next record after the last would be.
- `start: null` means the service holds nothing.
- `stations` is the full list of available stations, it is not guarantied that each station starts and ends at `start`/`end`.

### Query a range

`POST /v1/phasors`, `Content-Type: application/json`, `x-request-id: 9f1c….1`:

```json
{
  "version": "v1",
  "stations": ["NO 12345", "NO 54321"],
  "start": "2026-01-01T00:00:01Z",
  "end": "2026-01-01T00:00:02Z",
  "limit": 30000
}
```

- `stations` filters by station ID; omitted or null means all stations.
  An empty list is rejected with HTTP 422, since it is likely unintentional.
- `start` and `end` are ISO timestamps; null means the corresponding coverage bound.
- `limit` is the maximum number of timestamp records in the answer (a page), not
  of phasor rows: a record holds the rows of every station at one instant, however
  many there are.
- `x-request-id` optional header is used to match request_id in logs between client and server. Is automatically generated on server if omitted.
- `Accept` optional header says how the client wants the answer streamed: see
  "Formats" below. The request body is always JSON.

### Pages

The client reads a long range as pages. It asks for `limit` timestamp records from
`start`; when a page holds `limit` of them, it asks again from one
microsecond after the last one's timestamp, until a page comes back short or
the range ends. Each page is its own query, with its own `x-request-id` header
(`<id>.<n>`).

- A page is bounded by timestamp records, not by time or by phasor rows, so a
  gap of weeks costs one query and a range of months is many small ones.
- Records are ordered by timestamp. A record holds every station at one
  timestamp, so no timestamp is split across pages, and the backend makes one
  `PmuFrame` of each record as it arrives. A record whose `msg.ts` is earlier
  than the one before it fails the stream. The sampling interval is 20 ms (50 Hz).
- A malformed body is `422`. Refuse whatever you can
  refuse *before* the first message: once the body starts, the status is sent.

## The streamed response

`200`. A stream of messages, in one of two formats (see "Formats"), the default
being NDJSON: `Content-Type: application/x-ndjson`, one JSON object per line,
UTF-8, each line ending in `\n`. The messages are:

| Message | Shape | When |
|---|---|---|
| timestamp | `{"kind": "timestamp", "msg": {...}}` | once per timestamp, ordered by `msg.ts`, inside `[start, end)` |
| end | `{"kind": "end", "msg": {"count": 60}}` | exactly once, last, when the query is complete |
| error | `{"kind": "error", "msg": {"message": "..."}}` | instead of `end`, when the query failed part way |

A body that stops without an `end` or `error` message is a broken connection, not
an empty answer, and the client fails the stream.

**Let the connection pace you.** Stream records as you read them, rather than
building the whole answer first. The client reads a message only when its player
wants the next frame, so a replay at real time holds the connection open for
the length of the page, and TCP backpressure paces your reads.

**Cancellation is closing the connection.** The client closes it on a seek,
or when the viewer leaves. Stop reading the store when the write fails. There
is no cancel route.

Set `X-Accel-Buffering: no` and `Cache-Control: no-cache`, so a proxy in
between does not buffer the stream into one blob.

### Formats

A service answers in NDJSON, which every client reads, and may also answer in
MessagePack, which is half the bytes and cheaper to decode (a record of a hundred
stations is 41 kB as a JSON line and 21 kB as MessagePack, and decodes in about
two thirds of the time). The client says which it prefers in `Accept`, and the
service says which it sent in `Content-Type`; the client reads what it is given:

| `Content-Type` | Stream |
|---|---|
| `application/x-ndjson` | One JSON object per line. The default: what a service sends when `Accept` is missing, names neither type or the service has no MessagePack |
| `application/x-msgpack` | Each message is a 4-byte big-endian unsigned length, then that many bytes of one MessagePack map, with the same keys and values as the JSON object. Timestamps (`ts`, `msg.ts`) are the MessagePack timestamp extension, in UTC |

- The client asks for MessagePack by default: `Accept: application/x-msgpack,
  application/x-ndjson;q=0.5`. A service that only speaks NDJSON ignores that and
  answers NDJSON, which the client reads, so such a service needs no change.
  `REMOTE_FORMAT=json` asks for NDJSON only.
- A service that speaks MessagePack answers it when the `Accept` header prefers it
  (by `q`, then by order) and NDJSON otherwise. The `end` and `error` messages are
  in the same format as the rest.
- The messages mean the same in both: "The record" below is written in JSON, and the
  MessagePack map has the same keys. A MessagePack stream that stops in the middle of
  a message, or without an `end` or `error`, fails like a broken NDJSON one.

## The record

A `timestamp` record holds every phasor of every station at one instant, as
parallel arrays: index `i` of each array describes the same phasor row. Here,
one station with three phases:

```json
{
  "mRID": "9f1c….1",
  "v"   : 1,
  "ts"  : "2026-11-03T00:00:01.05Z",
  "seq" : 1,
  "kind": "timestamp",
  "msg" : {
    "ts"     : "2026-01-01T00:00:01.05Z",
    "len"    : 3,
    "country": ["NO"     , "NO"     , "NO"     ],
    "pmu"    : [12345    , 12345    , 12345    ],
    "peer"   : ["Ba1"    , "Ba1"    , "Ba1"    ],
    "kv_feed": [420      , 420      , 420      ],
    "phase"  : [1        , 2        , 3        ],
    "freq"   : [    50.00,     50.00,     50.00],
    "rocof"  : [     0.01,      0.01,      0.01],
    "v_mag"  : [226382.95, 226382.95, 226382.95],
    "i_mag"  : [     0.94,      0.94,      0.94],
    "v_ang"  : [   -85.67,    154.33,     34.33],
    "i_ang"  : [   -85.67,    154.33,     34.33]
  }
}
```

- `mRID` carries the `x-request-id` on every response message (`timestamp`, `end`,
  or `error`).
- `v` is the version of the message format, the number `1`. (The query's own
  `version` is the string `"v1"`.)
- `ts` is the time response chunk was created
- `seq` is the chunk number
- `kind` is the type of the `msg` record.
- `msg.ts` is the timestamp of all the rows of the record.
- `msg.len` is the number of phasor rows. Every array below has exactly this
  many entries; a record where one differs fails the stream.
- `msg.country` and `msg.pmu` together are the station ID, `"<country> <pmu>"`
  (`"NO 12345"`), matching the IDs in coverage and the `stations` query filter.
  `country` is a two-letter code. `pmu` is a number, and the client writes it as
  five digits, so `42` is `"NO 00042"`: coverage and the filter use that form too.
- `msg.freq` and `msg.rocof` are the station's frequency (Hz) and rate of change
  of frequency (Hz/s), repeated on every row of the same station.
- `msg.peer` is the code of the other end of the feed (`Ba1`), and `msg.kv_feed`
  its nominal voltage in kV (420, 300, 132, ...).
- `msg.phase` is `1`, `2` or `3`.
- `msg.v_mag` and `msg.i_mag` are the voltage (volts, phase to neutral) and the
  current (amps) of the row.
- `msg.v_ang` and `msg.i_ang` are their phase angles, in degrees, between -180
  and 180.
- No value is `null`: the arrays hold numbers only, and a message with a `null`
  in one fails the stream.
- The remote schema is `PhasorsResponse` in `pswamp_models.remote_data`;
  it is not the downstream `PmuFrame` schema. The backend builds one frame per
  record and one group of six columns per phasor row, labelled with the row's
  station ID: `f` and `df` (Hz, Hz/s), `V_Magnitude` (kV, converted from volts),
  `I_Magnitude` (A), `V_Angle` and `I_Angle` (degrees). The columns of a row
  have the channel names `f`, `df`, and `<kv_feed>_<peer>_U_L<phase>` and
  `<kv_feed>_<peer>_I_L<phase>` for the voltage and the current
  (`420_Ba1_U_L1`).
  Its stable stream ID is the configured source instance name.

## The client

A deployment names the source in its pipeline's source list, either in
`pipelines/<app>.toml` (`[[sources]] name = "remote"`, `module = "remote-history"`)
or, as compose and k8s do, through the environment; each source reads its own
`{NAME}_{SETTING}` variables, `REMOTE_*` for the source named `remote`:

```shell
PMU_TEST_STREAMER_SOURCES=sample:sample-replay,live:live-synthetic,remote:remote-history
REMOTE_URL=http://remote-data:8100      # required
REMOTE_TIMEOUT=30                       # seconds; default 30
REMOTE_COVERAGE_TIMEOUT=10              # seconds; default 10
REMOTE_PAGE=30000                       # timestamp records per query; default 30000
REMOTE_FORMAT=msgpack                   # msgpack or json; default msgpack
```

- `REMOTE_TIMEOUT` bounds the wait for a response to start, and for each next
  message while the client is reading. A paused replay reads nothing and is not
  timed out.
- `REMOTE_PAGE` is each query's `limit`, in timestamp records: 30000 is ten minutes at 50 Hz.
- `REMOTE_FORMAT` is what the client asks for in `Accept` (see "Formats"): `msgpack`,
  the default, prefers MessagePack and accepts NDJSON; `json` asks for NDJSON only. Either
  way the client reads what the service answers.
- `REMOTE_COVERAGE_TIMEOUT` bounds `GET /v1/coverage`, which a seek and a
  switch to the source wait on. A switch away from a source that hangs does
  not wait: it stops the command in progress.
- An unreachable service, a non-200 status, an `error` message and a missing
  `end` message all fail the stream. The player stops and shows the error, which
  also reaches the error tray.

## Checking a service

The conformance suite that every source passes (`pswamp_core.testing.SourceConformance`)
is the acceptance test.
Point `RemoteHistory` at your service and run it:

```python
class TestOurService(SourceConformance):
    @pytest.fixture
    def source_under_test(self):
        return RemoteHistory("remote", url="http://our-service:8100")   # name, then settings

    @pytest.fixture
    def conformance_records(self):
        return [...]    # what the service holds, in order
```

`modules/remote-history/tests/` does exactly this against the stub.

## Not settled yet

- Authentication and TLS between p-SWAMP and the service.
- Limits: concurrent queries, rate. (The size of a query is `limit`.)
- Models beyond `pmu.frame`, and how a schema change is versioned and agreed.
- Readiness of the store behind the service (`/healthz` is the process only).
