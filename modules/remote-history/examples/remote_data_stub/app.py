# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""The contract's REST surface over a history ``SourceModule``:

    GET  /health/live                     200 {status}
    GET  /health/ready                    200 {status}
    GET  /v1/coverage                     200 {start, end, stations: [{id, name}]}
    POST /v1/queries   RemoteDataQuery    200 NDJSON: station records, then one end or error line

A client that closes the connection has cancelled: Starlette stops the
generator where it stands.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from pydantic import TypeAdapter

from pswamp_core.log import get_logger
from pswamp_core.sources import SourceModule, SourceSet
from pswamp_models.remote_data import (
    RemoteDataQuery,
    RecordResponse,
    EndResponse,
    ErrorResponse,
    ErrorMessage,
    EndMessage,
)

__all__ = ["create_app"]

logger = get_logger("remote-data-stub")

#: Keeps a proxy from buffering the stream into one blob.
STREAM_HEADERS = {"X-Accel-Buffering": "no", "Cache-Control": "no-cache"}


#: The two stations ``RecordResponse.test_record`` knows; any further station is a relabelled copy of one.
BASE_STATIONS = ("NO 12345", "NO 54321")


def station_ids(count: int) -> list[str]:
    """``count`` station ids: the two base stations, then copies named ``NO 20000``, ``NO 20001``, ..."""
    return [*BASE_STATIONS, *(f"NO {20000 + n}" for n in range(max(count - len(BASE_STATIONS), 0)))][:count]


def _record(request_id: str, ts: datetime, seq: int, station_id: str, index: int) -> RecordResponse:
    if station_id in BASE_STATIONS:
        return RecordResponse.test_record(request_id, ts, seq, station_id=station_id)
    record = RecordResponse.test_record(request_id, ts, seq, station_id=BASE_STATIONS[index % len(BASE_STATIONS)])
    tag = station_id.replace(" ", "")
    phasors = [
        phasor.model_copy(
            update={"station": tag, "name": phasor.name.replace(f"{phasor.kv}_{phasor.station}", f"{phasor.kv}_{tag}", 1)}
        )
        for phasor in record.msg.phasors
    ]
    msg = record.msg.model_copy(update={"id": station_id, "name": f"{station_id} stasjon", "phasors": phasors})
    return record.model_copy(update={"msg": msg})


#: Rows of values the stub serves: each station's records are built for ``TABLE_ROWS``
#: instants spread over ``TABLE_SPAN``, once, and a frame takes the row of its place in
#: that span. A timestamp always gets the same values, and the values repeat every span.
TABLE_ROWS = 50
TABLE_SPAN = timedelta(seconds=1)
_TABLE_START = datetime(2026, 1, 1, tzinfo=timezone.utc)

_STR, _DATETIME = TypeAdapter(str), TypeAdapter(datetime)


class RecordTable:
    """Pre-built record lines, so that a frame costs no model.

    Building a record (``_record``: 8 validated models, then relabelled) is what bounded
    the stub, at ~3 clients a core with 122 stations at 50 Hz. Each row is rendered once
    as the JSON of its ``msg``, less ``msg.ts``; a line splices in what differs per frame:
    ``mRID``, ``ts``, ``seq`` and the frame's timestamp. ``RecordTable.line`` equals
    ``RecordResponse.to_line`` of that record, byte for byte (the stub's tests hold it).
    """

    def __init__(self) -> None:
        self._rows: dict[tuple[str, int], list[bytes]] = {}

    def rows(self, station_id: str, index: int) -> list[bytes]:
        """A station's rows; ``index`` is its place in the query, which picks the base
        station a copy follows, as ``_record`` does. Built on first use."""
        key = (station_id, index % len(BASE_STATIONS))
        if key not in self._rows:
            step = TABLE_SPAN / TABLE_ROWS
            self._rows[key] = [
                _msg_tail(_record("", _TABLE_START + row * step, 0, station_id, index)) for row in range(TABLE_ROWS)
            ]
        return self._rows[key]

    @staticmethod
    def row(ts: datetime) -> int:
        """The row of a timestamp: its place in its ``TABLE_SPAN``."""
        span_us = TABLE_SPAN // timedelta(microseconds=1)
        return (ts - _TABLE_START) // timedelta(microseconds=1) % span_us * TABLE_ROWS // span_us

    def line(self, request_id: str, ts: datetime, seq: int, station_id: str, index: int, now: datetime) -> bytes:
        """One record line; ``answer`` builds the same from parts it renders once a frame."""
        head, mid = frame_parts(_STR.dump_json(request_id), ts, now)
        return head + str(seq).encode() + mid + self.rows(station_id, index)[self.row(ts)]


def frame_parts(mrid: bytes, ts: datetime, now: datetime) -> tuple[bytes, bytes]:
    """What goes before and after ``seq`` in every line of a frame."""
    head = b'{"mRID":' + mrid + b',"v":"v1","ts":' + _DATETIME.dump_json(now) + b',"seq":'
    return head, b',"kind":"record","msg":{"ts":' + _DATETIME.dump_json(ts) + b","


def _msg_tail(record: RecordResponse) -> bytes:
    """``record.msg`` as JSON from its first field after ``ts``, with the line's end."""
    msg = record.msg.model_dump_json(by_alias=True).encode()
    first, tail = msg.split(b",", 1)
    assert first.startswith(b'{"ts":"'), "msg.ts is no longer msg's first field"
    return tail + b"}\n"


def create_app(source: SourceModule, *, stations: int = len(BASE_STATIONS)) -> FastAPI:
    # A set of one reads the source as the core does: opened on first use, a
    # record without a timestamp dropped, nothing at or past the range's end.
    sources = SourceSet([source])
    all_stations = station_ids(stations)
    table = RecordTable()
    for index, station in enumerate(sorted(all_stations)):  # the rows of a query for every station
        table.rows(station, index)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        await sources.close()


    app = FastAPI(title="p-SWAMP remote data stub", lifespan=lifespan)

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}


    @app.get("/health/ready")
    async def ready() -> dict[str, str]:
        return {"status": "ok"}


    @app.get("/v1/coverage")
    async def coverage() -> dict:
        held = await sources.coverage()
        return {
            "start": held and held.start,
            "end"  : held and held.end,
            "stations": [
                {"id": "NO 12345", "name": "NO 12345 stasjon AB3"},
                {"id": "NO 54321", "name": "NO 54321 stasjon BA1"},
                *({"id": station, "name": f"{station} stasjon"} for station in all_stations[len(BASE_STATIONS):]),
            ],
        }


    @app.post("/v1/queries")
    async def queries(
        query: RemoteDataQuery,
        request: Request,
    ) -> StreamingResponse:
        request_id = request.headers.get("x-request-id") or str(uuid4())
        headers = STREAM_HEADERS.copy()
        headers["x-request-id"] = request_id
        return StreamingResponse(
            answer(request_id, query),
            media_type="application/x-ndjson",
            headers=headers,
        )


    async def answer(request_id: str, query: RemoteDataQuery) -> AsyncIterator[bytes]:
        logger.info(f"query {request_id}: {query.stations} [{query.start}, {query.end}) limit {query.limit}")

        stations = sorted(query.stations if query.stations is not None else all_stations)

        seq = 1
        rows = [table.rows(station, index) for index, station in enumerate(stations)]
        mrid = _STR.dump_json(request_id)

        try:
            if stations:
                stream = await sources.consume(query.start, query.end)
                async with contextlib.aclosing(stream):
                    async for frame in stream:
                        # Every station at a timestamp is sent, even past the limit.
                        head, mid = frame_parts(mrid, frame.timestamp, datetime.now())
                        row = table.row(frame.timestamp)
                        yield b"".join(
                            head + str(seq + index).encode() + mid + lines[row]
                            for index, lines in enumerate(rows)
                        )
                        seq += len(stations)
                        if query.limit is not None and seq > query.limit:
                            break
        except Exception as error:  # past the first byte a failure is a line
            yield ErrorResponse(
                mrid = request_id,
                v    = "v1",
                ts   = datetime.now(timezone.utc),
                seq  = seq,
                kind = "error",
                msg  = ErrorMessage(message = f"{type(error).__name__}: {error}"),
            ).to_line()
            return

        yield EndResponse(
            mrid = request_id,
            v    = "v1",
            ts   = datetime.now(timezone.utc),
            seq  = seq,
            kind = "end",
            msg  = EndMessage(count = seq - 1),
        ).to_line()
        logger.info(f"query {request_id}: sent {seq - 1} records")
    return app
