# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""The contract's REST surface over a history ``SourceModule``:

    GET  /health/live                     200 {status}
    GET  /health/ready                    200 {status}
    GET  /v1/coverage                     200 {start, end, stations: [{id, name}]}
    POST /v1/phasors   RemoteDataQuery    200 one record per timestamp, then one end or error message,
                                          NDJSON, or length-prefixed MessagePack when the Accept header asks

A client that closes the connection has cancelled: Starlette stops the
generator where it stands.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import msgspec
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from pydantic import TypeAdapter

from pswamp_core.log import get_logger
from pswamp_core.sources import SourceModule, SourceSet
from pswamp_models.remote_data import (
    RemoteDataQuery,
    PhasorsData,
    RemoteDataResult,
    PhasorsResponse,
    EndResponse,
    ErrorResponse,
    ErrorMessage,
    EndMessage,
)

__all__ = ["create_app", "negotiate"]

logger = get_logger("remote-data-stub")

#: Keeps a proxy from buffering the stream into one blob.
STREAM_HEADERS = {"X-Accel-Buffering": "no", "Cache-Control": "no-cache"}

#: What a client may be answered in: NDJSON, which every client reads, or MessagePack, each message
#: behind a 4-byte big-endian length.
NDJSON = "application/x-ndjson"
MSGPACK = "application/x-msgpack"


def negotiate(accept: str | None) -> str:
    """The media type to answer in: of the two supported, the one the ``Accept`` header prefers (by
    ``q``, then by order), and NDJSON when it names neither or none."""
    best, best_q = NDJSON, 0.0
    for part in (accept or "").split(","):
        media, *params = (piece.strip() for piece in part.split(";"))
        media = media.lower()
        if media not in (NDJSON, MSGPACK):
            continue
        q = 1.0
        for param in params:
            if param.startswith("q="):
                with contextlib.suppress(ValueError):
                    q = float(param[2:])
        if q > best_q:
            best, best_q = media, q
    return best


def encode(message: RemoteDataResult, media: str) -> bytes:
    """One message of the answer: a JSON line, or a length-prefixed MessagePack map of the same fields."""
    if media == MSGPACK:
        body = msgspec.msgpack.encode(message.model_dump(by_alias=True))
        return len(body).to_bytes(4, "big") + body
    return message.to_line()


#: The two stations with fixed values in ``PhasorsResponse.test_record``; any further station gets values derived from its number.
BASE_STATIONS = ("NO 12345", "NO 54321")


def station_ids(count: int) -> list[str]:
    """``count`` station ids: the two base stations, then copies named ``NO 20000``, ``NO 20001``, ..."""
    return [*BASE_STATIONS, *(f"NO {20000 + n}" for n in range(max(count - len(BASE_STATIONS), 0)))][:count]


#: Rows of values the stub serves: each station's phasors are built for ``TABLE_ROWS``
#: instants spread over ``TABLE_SPAN``, once, and a frame takes the row of its place in
#: that span. A timestamp always gets the same values, and the values repeat every span.
TABLE_ROWS = 50
TABLE_SPAN = timedelta(seconds=1)
_TABLE_START = datetime(2026, 1, 1, tzinfo=timezone.utc)

_STR, _DATETIME = TypeAdapter(str), TypeAdapter(datetime)

#: ``PhasorsData``'s columns, in the order it serialises them after ``ts`` and ``len``.
_COLUMNS = tuple(name for name in PhasorsData.model_fields if name not in ("ts", "len"))
_COLUMN_ADAPTERS = {name: TypeAdapter(PhasorsData.model_fields[name].annotation) for name in _COLUMNS}


class RecordTable:
    """Pre-built record lines, so that a frame costs no model.

    Building a record (``PhasorsResponse.test_record``: a sine per value, 11 columns of
    three rows per station) is what bounded the stub with many stations at 50 Hz. Each
    station's columns are rendered once per row, as the JSON of their items; a line
    splices in what differs per frame: ``mRID``, ``ts``, ``seq``, the frame's timestamp
    and the stations' items joined column by column. ``RecordTable.line`` equals
    ``PhasorsResponse.to_line`` of that record, byte for byte (the stub's tests hold it).
    """

    def __init__(self) -> None:
        self._rows: dict[str, list[tuple[int, list[bytes]]]] = {}

    def rows(self, station_id: str) -> list[tuple[int, list[bytes]]]:
        """A station's rows, each its number of phasor rows and its items of every
        column. Built on first use."""
        if station_id not in self._rows:
            step = TABLE_SPAN / TABLE_ROWS
            rows = []
            for row in range(TABLE_ROWS):
                msg = PhasorsResponse.test_record("", _TABLE_START + row * step, 0, [station_id]).msg
                rows.append((msg.len, [_COLUMN_ADAPTERS[name].dump_json(getattr(msg, name))[1:-1] for name in _COLUMNS]))
            self._rows[station_id] = rows
        return self._rows[station_id]

    @staticmethod
    def row(ts: datetime) -> int:
        """The row of a timestamp: its place in its ``TABLE_SPAN``."""
        span_us = TABLE_SPAN // timedelta(microseconds=1)
        return (ts - _TABLE_START) // timedelta(microseconds=1) % span_us * TABLE_ROWS // span_us

    @staticmethod
    def msg_tail(rows: list[list[tuple[int, list[bytes]]]], row: int) -> bytes:
        """``msg`` from ``len`` on, for the stations' ``rows``, with the line's end."""
        stations = [station[row] for station in rows]
        columns = (
            b'"' + name.encode() + b'":[' + b",".join(items[column] for _, items in stations) + b"]"
            for column, name in enumerate(_COLUMNS)
        )
        return b'"len":' + str(sum(count for count, _ in stations)).encode() + b"," + b",".join(columns) + b"}}\n"

    def line(self, request_id: str, ts: datetime, seq: int, station_ids: list[str], now: datetime) -> bytes:
        """One record line; ``answer`` builds the same from parts it renders once a frame."""
        head, mid = frame_parts(_STR.dump_json(request_id), ts, now)
        rows = [self.rows(station) for station in station_ids]
        return head + str(seq).encode() + mid + self.msg_tail(rows, self.row(ts))


def frame_parts(mrid: bytes, ts: datetime, now: datetime) -> tuple[bytes, bytes]:
    """What goes before and after ``seq`` in every line of a frame."""
    head = b'{"mRID":' + mrid + b',"v":1,"ts":' + _DATETIME.dump_json(now) + b',"seq":'
    return head, b',"kind":"timestamp","msg":{"ts":' + _DATETIME.dump_json(ts) + b","


def create_app(source: SourceModule, *, stations: int = len(BASE_STATIONS)) -> FastAPI:
    # A set of one reads the source as the core does: opened on first use, a
    # record without a timestamp dropped, nothing at or past the range's end.
    sources = SourceSet([source])
    all_stations = station_ids(stations)
    table = RecordTable()
    for station in all_stations:
        table.rows(station)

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


    @app.post("/v1/phasors")
    async def phasors(
        query: RemoteDataQuery,
        request: Request,
    ) -> StreamingResponse:
        request_id = request.headers.get("x-request-id") or str(uuid4())
        media = negotiate(request.headers.get("accept"))
        headers = STREAM_HEADERS.copy()
        headers["x-request-id"] = request_id
        return StreamingResponse(
            answer(request_id, query, media),
            media_type=media,
            headers=headers,
        )


    async def answer(request_id: str, query: RemoteDataQuery, media: str) -> AsyncIterator[bytes]:
        logger.info(f"query {request_id}: {query.stations} [{query.start}, {query.end}) limit {query.limit} as {media}")

        stations = sorted(query.stations if query.stations is not None else all_stations)

        seq = 1
        rows = [table.rows(station) for station in stations]
        mrid = _STR.dump_json(request_id)

        try:
            if stations:
                stream = await sources.consume(query.start, query.end)
                async with contextlib.aclosing(stream):
                    async for frame in stream:
                        # One record per timestamp, holding every station. ``limit`` counts these
                        # records, not the phasor rows in them.
                        if media == MSGPACK:
                            yield encode(PhasorsResponse.test_record(request_id, frame.timestamp, seq, stations), media)
                        else:
                            head, mid = frame_parts(mrid, frame.timestamp, datetime.now())
                            yield head + str(seq).encode() + mid + table.msg_tail(rows, table.row(frame.timestamp))
                        seq += 1
                        if query.limit is not None and seq > query.limit:
                            break
        except Exception as error:  # past the first byte a failure is a message
            yield encode(ErrorResponse(
                mrid = request_id,
                v    = 1,
                ts   = datetime.now(timezone.utc),
                seq  = seq,
                kind = "error",
                msg  = ErrorMessage(message = f"{type(error).__name__}: {error}"),
            ), media)
            return

        yield encode(EndResponse(
            mrid = request_id,
            v    = 1,
            ts   = datetime.now(timezone.utc),
            seq  = seq,
            kind = "end",
            msg  = EndMessage(count = seq - 1),
        ), media)
        logger.info(f"query {request_id}: sent {seq - 1} records")
    return app
