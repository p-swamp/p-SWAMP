# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""``RemoteHistory``: a history source over a remote data service.

The deployment runs a small REST service in front of whatever store holds its
history; this source speaks the contract (doc/remote-data-integration-contract.md)
and knows nothing of the store::

    REMOTE_URL=http://remote-data-stub:8100
    REMOTE_TIMEOUT=30
    REMOTE_COVERAGE_TIMEOUT=10
    REMOTE_PAGE=30000
    REMOTE_FORMAT=msgpack
    REMOTE_WORKERS=0

- ``acoverage`` is ``GET /v1/coverage``.
- ``aread`` is ``POST /v1/phasors``, targeting ``PAGE`` timestamp records (not
  phasor rows): each streamed message is one timestamp, holding the phasors of
  every station at that instant. A full
  page is followed by the next, from the instant after its last timestamp, so
  a range of months is many small queries and a gap of weeks costs none. The
  connection paces the service, and
  closing the stream early (a seek) closes the connection, which is the
  service's cue to stop.
- ``FORMAT`` (default ``msgpack``) is what the source asks the service to stream: ``msgpack``
  (length-prefixed MessagePack messages, about half the bytes and cheaper to decode) or ``json``
  (NDJSON). It is only what is asked for: the service says what it sent in its ``Content-Type``,
  and a service that speaks only NDJSON is read as NDJSON whatever ``FORMAT`` is.
- ``TIMEOUT`` bounds the wait for a response to start and for the messages of each
  stream chunk;
  a paused replay reads nothing and is not timed out.
- ``COVERAGE_TIMEOUT`` bounds the coverage call, which a seek and a switch
  to this source wait on.
- ``WORKERS`` (default 0: none) is the most worker processes (``worker.py``) that read, decode
  and map the stream to PMU columns, shared by every instance in the process, so that several
  streams use several cores. Decoding and mapping a timestamp of a hundred phase rows is a few
  milliseconds of Python, and one process runs one core's worth of it, whatever the number of
  threads. The server only builds each ``PmuFrame``. Not with ``http_client``, which cannot
  cross into a process.

Written as async code, because the data is: a script calls the synchronous
``read`` and ``coverage``, which drive these on a private event loop. A client
is made per call (one ``aread``, all its pages) and closed at its end (an
``httpx`` connection pool belongs to the loop it was made in, and each of those
calls may run in its own), unless ``http_client`` supplies one, as the tests do.
"""

# pyright: reportInvalidTypeForm=false

from __future__ import annotations

import asyncio
import collections
import contextlib
import itertools
from collections.abc import AsyncIterator, AsyncGenerator
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import httpx
import msgspec

from pswamp_core.time_range import TimeRange
from pswamp_core.playable import Playable
from pswamp_core.settings import EnvSetting
from pswamp_core.sources import SourceModule
from pswamp_core.util.msgspec_models import struct_type
from pswamp_core.util.time import ensure_utc
from pswamp_models.pmu import PmuFrame, PmuHeader
from pswamp_models.remote_data import PhasorsData, RemoteDataQuery
from pswamp_models.remote_data.messages import EndResponse, ErrorResponse, PhasorsResponse

from .worker import shared_pool

__all__ = ["RemoteHistory"]

_MICROSECOND = timedelta(microseconds=1)

#: How many timestamps from the start of the history are read to find its data rate.
_RATE_PROBE = 5
#: The rate of a history with fewer than two timestamps, which has none: the contract's 20 ms interval.
_CONTRACT_RATE = 50.0


# msgspec parses the lines instead of pydantic for more performance.
# Its structs are derived from the contract's models, so they cannot drift from them.
# The lines' envelope (mRID, v, ts, seq) is not used, so msgspec skips it.
_ENVELOPE = ("mrid", "v", "ts", "seq")
_PhasorsData = struct_type(PhasorsData)
_PhasorsRes  = struct_type(PhasorsResponse, exclude=_ENVELOPE, tag_field="kind")
_EndRes      = struct_type(EndResponse    , exclude=_ENVELOPE, tag_field="kind")
_ErrorRes    = struct_type(ErrorResponse  , exclude=_ENVELOPE, tag_field="kind")
_RESPONSE_JSON    = msgspec.json.Decoder(_PhasorsRes | _EndRes | _ErrorRes)
_RESPONSE_MSGPACK = msgspec.msgpack.Decoder(_PhasorsRes | _EndRes | _ErrorRes)

#: The two ways a service may stream its answer (doc/remote-data-integration-contract.md): NDJSON,
#: which every service speaks, and MessagePack, each message behind a 4-byte big-endian length.
_NDJSON = "application/x-ndjson"
_MSGPACK = "application/x-msgpack"
_LENGTH = 4
_FORMATS = ("msgpack", "json")
#: What each ``FORMAT`` asks for. MessagePack is asked for with NDJSON as the fallback, so that a
#: service that has only NDJSON still answers.
_ACCEPT = {"msgpack": f"{_MSGPACK}, {_NDJSON};q=0.5", "json": _NDJSON}

_PhasorsDataLike     = PhasorsData     | _PhasorsData
_PhasorsResponseLike = PhasorsResponse | _PhasorsRes
_EndResponseLike     = EndResponse     | _EndRes
_ErrorResponseLike   = ErrorResponse   | _ErrorRes

#: The labels of a frame's columns: station, channel, measurement and unit of each. Four lists as long
#: as the frame, and the same for as long as the rows are the same ones.
Layout = tuple[list[str], list[str], list[str], list[str]]

#: One timestamp as the worker sends it: its time, its values, and its layout when that is not the
#: one of the timestamp before (so a worker sends the labels once, not with every frame).
Columns = tuple[datetime, list[float | None], Layout | None]

#: Columns each phasor row contributes: f, df, then the magnitude and the angle of its phasor.
_PER_ROW = 4

#: What a row's magnitude and angle are, and the magnitude's unit, by the row's ``voltage``.
_MEASUREMENTS = {
    True: ("V_Magnitude", "V_Angle", "kV"),
    False: ("I_Magnitude", "I_Angle", "A"),
}


class _Layouts:
    """What a stream's phasor rows are, kept from record to record. The labels of the columns follow
    from who and what each row is (PMU, phasor, voltage or current), which hardly ever
    changes, so they are built when it does, and ``rows_for`` says ``None`` for every record in
    between. Building them is most of what mapping a record costs, and the labels are most of a
    frame's bytes."""

    def __init__(self) -> None:
        self._identity: tuple | None = None

    def rows_for(self, record: _PhasorsDataLike) -> Layout | None:
        identity = (record.station, record.phasor, record.voltage)
        if identity == self._identity:
            return None

        self._identity = identity
        count = record.len
        # One slice per column kind (they run in C) over names built once per row, instead of a Python
        # step for each of the four labels of each row.
        magnitudes, angles, units = zip(*(_MEASUREMENTS[voltage] for voltage in record.voltage)) if count else ((), (), ())

        stations = [""] * (_PER_ROW * count)
        for column in range(_PER_ROW):
            stations[column::_PER_ROW] = record.station
        channels = [""] * (_PER_ROW * count)
        channels[0::_PER_ROW] = ["f" ] * count
        channels[1::_PER_ROW] = ["df"] * count
        channels[2::_PER_ROW] = record.phasor
        channels[3::_PER_ROW] = record.phasor
        measurements = [""] * (_PER_ROW * count)
        measurements[0::_PER_ROW] = ["f" ] * count
        measurements[1::_PER_ROW] = ["df"] * count
        measurements[2::_PER_ROW] = magnitudes
        measurements[3::_PER_ROW] = angles
        unit_labels = [""] * (_PER_ROW * count)
        unit_labels[0::_PER_ROW] = ["Hz"  ] * count
        unit_labels[1::_PER_ROW] = ["Hz/s"] * count
        unit_labels[2::_PER_ROW] = units
        unit_labels[3::_PER_ROW] = ["deg" ] * count
        return stations, channels, measurements, unit_labels


def _header(layout: Layout, rate: float) -> PmuHeader:
    station, channel, measurement, units = layout
    return PmuHeader(station=station, channel=channel, measurement=measurement, units=units, data_rate=rate)


def _split_lines(data: bytes) -> tuple[list[bytes], bytes]:
    """The whole NDJSON lines in ``data``, and what follows the last newline."""
    *lines, rest = data.split(b"\n")
    return lines, rest


def _split_frames(data: bytes) -> tuple[list[bytes], bytes]:
    """The whole MessagePack messages in ``data`` (each behind its 4-byte big-endian length), and
    the start of the one whose end has not arrived."""
    frames: list[bytes] = []
    at = 0
    while len(data) - at >= _LENGTH:
        end = at + _LENGTH + int.from_bytes(data[at:at + _LENGTH], "big")
        if end > len(data):
            break
        frames.append(data[at + _LENGTH:end])
        at = end
    return frames, data[at:]


class RemoteHistory(Playable, SourceModule):
    """A history from a remote data service. ``http_client`` (an
    ``httpx.AsyncClient``) replaces the connection, for tests."""

    name = "remote-history"
    kind = "history"
    outputs = (PmuFrame,)
    env_settings = (
        EnvSetting("URL", "Base URL of the remote data service, e.g. http://remote-data:8100", required=True),
        EnvSetting("TIMEOUT", "Seconds to wait for an answer to start, and for the lines of each timestamp", default="30", kind="seconds"),
        EnvSetting("COVERAGE_TIMEOUT", "Seconds to wait for the coverage, which a seek waits on", default="10", kind="seconds"),
        EnvSetting("PAGE", "Timestamp records per query (not phasor rows); a full page is followed by the next", default="30000", kind="int"),
        EnvSetting("FORMAT", "What to ask the service to stream: msgpack (length-prefixed MessagePack) or json (NDJSON); a service that only speaks NDJSON is read as such", default="msgpack"),
        EnvSetting("WORKERS", "Most worker processes that read, decode and map the stream, shared by all streams (0: in this process)", default="0", kind="int"),
    )

    def __init__(
        self,
        source: str | None = None,
        *,
        http_client: Any | None = None,
        **settings: Any,
    ) -> None:
        super().__init__(source, **settings)
        self.url: str = self.settings.url.rstrip("/")
        self.timeout: float = self.settings.timeout.total_seconds()
        self.coverage_timeout: float = self.settings.coverage_timeout.total_seconds()
        self.page: int = self.settings.page
        if not isinstance(self.page, int) or self.page < 1:
            raise ValueError(f"{type(self).__name__}: PAGE must be a positive number of records, not {self.page!r}")
        self.format: str = str(self.settings.format).strip().lower()
        if self.format not in _FORMATS:
            raise ValueError(f"{type(self).__name__}: FORMAT must be one of {', '.join(_FORMATS)}, not {self.settings.format!r}")
        self.workers: int = self.settings.workers
        if not isinstance(self.workers, int) or self.workers < 0:
            raise ValueError(f"{type(self).__name__}: WORKERS must be a number of processes, not {self.workers!r}")
        if self.workers and http_client is not None:
            raise ValueError(f"{type(self).__name__}: a worker has a connection of its own, so WORKERS excludes http_client")
        self.rate: float | None = None  # frames/s: measured once, by the first read, then kept
        self._http_client = http_client


    @contextlib.asynccontextmanager
    async def _http(self) -> AsyncGenerator[Any, None]:
        if self._http_client is not None:
            yield self._http_client
            return
        async with httpx.AsyncClient(base_url=self.url, timeout=10.0) as http:
            yield http


    async def acoverage(self) -> TimeRange | None:
        try:
            async with self._http() as http:
                response = await http.get(
                    "/v1/coverage", timeout=self.coverage_timeout
                )
        except Exception as error:  # the message a person sees when the service is down
            raise ConnectionError(f"cannot reach {self.url or 'the service'}: {type(error).__name__}: {error}") from error
        response.raise_for_status()
        body = response.json()

        if body.get("start") is None:
            return None
        return TimeRange(
            _instant(body["start"]),
            None if body.get("end") is None else _instant(body["end"])
        )


    async def aread(
        self,
        start: datetime | None = None,
        end: datetime | None = None,
        stations: list[str] | None = None,
    ) -> AsyncIterator[PmuFrame]:
        rate = await self._measure_rate()
        columns = self._worker_columns(start, end, stations) if self.workers else self._acolumns(start, end, stations)
        # aclosing: a stream closed early (a seek) stops the worker's read too.
        header: PmuHeader | None = None  # one for as long as the layout is the same: built, hashed and compared once
        async with contextlib.aclosing(columns) as stream:
            async for timestamp, values, layout in stream:
                if layout is not None:
                    header = _header(layout, rate)
                if header is None:
                    raise RuntimeError(f"{self.source}: a frame came before its layout")
                yield self._to_frame(timestamp, values, header)


    async def _worker_columns(
        self,
        start: datetime | None,
        end: datetime | None,
        stations: list[str] | None,
    ) -> AsyncIterator[Columns]:
        """``_acolumns``, read by a worker process: only its results are made here."""
        spec = {
            "source": self.source, "url": self.url, "timeout": self.timeout,
            "coverage_timeout": self.coverage_timeout, "page": self.page, "format": self.format,
        }
        async with contextlib.aclosing(shared_pool(self.workers).columns(spec, start, end, stations)) as stream:
            async for item in stream:
                yield item


    async def _acolumns(
        self,
        start: datetime | None = None,
        end: datetime | None = None,
        stations: list[str] | None = None,
    ) -> AsyncIterator[Columns]:
        """Read and page timestamp records in the process that owns the connection."""
        window = TimeRange(start, end)
        request_id = uuid4().hex
        layouts = _Layouts()
        page_start = window.start
        async with self._http() as http:
            for page in itertools.count(1):
                page_id = f"{request_id}.{page}"
                query = RemoteDataQuery(
                    start=page_start,
                    end=window.end,
                    stations=stations,
                    limit=self.page,
                )
                received = 0
                last: datetime | None = None
                wanted = TimeRange(page_start, window.end)  # a service may send more; it is dropped
                async with contextlib.aclosing(self._timestamps(http, page_id, query)) as timestamps:
                    async for record in timestamps:
                        received += 1
                        timestamp = record.ts
                        if last is not None and timestamp < last:
                            raise RuntimeError(f"{self.source}: records are not in timestamp order")
                        last = timestamp
                        if wanted.contains(timestamp):
                            yield self._columns(record, layouts)
                if received < self.page or last is None:
                    return  # the service has no more
                following = last + _MICROSECOND
                if page_start is not None and following <= page_start:
                    raise RuntimeError(f"{self.source}: page {page_id} did not move past {page_start.isoformat()}")
                if window.end is not None and following >= window.end:
                    return
                page_start = following


    async def _measure_rate(self) -> float:
        """The history's data rate, read once off its first timestamps and kept: every frame of
        every read carries it, so it cannot change under a seek. One small query from the start
        of the history, closed after ``_RATE_PROBE`` timestamps; the rate is the closest spacing
        of them, so an outage among them does not slow it. A history with fewer than two
        timestamps has no spacing: the contract's rate, and the next read tries again."""
        if self.rate is None:
            timestamps: list[_PhasorsDataLike] = []
            async with self._http() as http:
                query = RemoteDataQuery(limit=self.page)
                async with contextlib.aclosing(self._timestamps(http, f"{uuid4().hex}.rate", query)) as stream:
                    async for record in stream:
                        timestamps.append(record)
                        if len(timestamps) >= _RATE_PROBE:
                            break
            self.rate = _data_rate(timestamps)
        return self.rate or _CONTRACT_RATE


    async def _timestamps(
        self,
        http: Any,
        request_id: str,
        query: RemoteDataQuery,
    ) -> AsyncIterator[_PhasorsDataLike]:
        """One page as timestamp records, decoded into only the fields the source uses.

        The answer is NDJSON or length-prefixed MessagePack, as its ``Content-Type`` says: a
        service that does not know MessagePack answers NDJSON, and is read so.

        ``TIMEOUT`` bounds the wait for one timestamp, not each message, and never
        spans a ``yield`` that a paused replay may hold for as long as it likes."""
        request = http.build_request(
            "POST", "/v1/phasors", json=query.model_dump(mode="json"),
            headers={"x-request-id": request_id, "accept": _ACCEPT[self.format]},
            timeout=httpx.Timeout(self.timeout, read=None),
        )
        try:
            async with asyncio.timeout(self.timeout):
                response = await http.send(request, stream=True)
        except Exception as error:
            raise ConnectionError(
                f"{self.source}: request {request_id} to {self.url} failed: {type(error).__name__}: {error}"
            ) from error
        try:
            if response.status_code != 200:
                await response.aread()
                raise RuntimeError(f"{self.source}: query refused: HTTP {response.status_code} {response.text[:200]}")
            binary = response.headers.get("content-type", "").partition(";")[0].strip().lower() == _MSGPACK
            split = _split_frames if binary else _split_lines
            chunks = response.aiter_bytes()
            ready: collections.deque[bytes] = collections.deque()  # whole messages, not yet read
            pending = b""  # the start of a message whose end has not arrived
            exhausted = False
            sent = 0
            last: datetime | None = None
            finished = False
            while not finished:
                record: _PhasorsDataLike | None = None
                async with asyncio.timeout(self.timeout):
                    while True:
                        # Messages are cut here out of the chunks as they arrive (one chunk may hold
                        # several, or end in the middle of one), which is cheaper than httpx's text
                        # decoding and line splitting: they go to msgspec as bytes.
                        while not ready:
                            if exhausted:
                                raise RuntimeError(f"{self.source}: the answer to request {request_id} stopped without an end line")
                            try:
                                chunk = await anext(chunks)
                            except StopAsyncIteration:
                                exhausted = True
                                if pending and binary:
                                    raise RuntimeError(
                                        f"{self.source}: the answer to request {request_id} stopped in the middle of a message"
                                    )
                                if pending:
                                    ready.append(pending)  # a last line with no newline
                                pending = b""
                                continue
                            complete, pending = split(pending + chunk)
                            ready.extend(complete)
                        message = ready.popleft()
                        if not binary and not message.strip():
                            continue
                        parsed = self._parse(message, request_id, binary=binary)
                        if parsed is None:  # the end message
                            finished = True
                            break
                        if last is not None and parsed.ts < last:
                            raise RuntimeError(f"{self.source}: records are not in timestamp order")
                        last = parsed.ts
                        if query.limit is not None and sent >= query.limit:
                            finished = True  # the service ignored the limit
                            break
                        record = parsed
                        sent += 1
                        break
                if record is not None:
                    yield record
        finally:
            await response.aclose()  # closing early closes the connection: the service stops


    def _parse(self, message: bytes, request_id: str, *, binary: bool = False) -> _PhasorsDataLike | None:
        """A timestamp message as its phasor data; ``None`` for end; errors fail the stream."""
        try:
            result = (_RESPONSE_MSGPACK if binary else _RESPONSE_JSON).decode(message)
        except msgspec.DecodeError as error:
            shown = message[:80].hex() if binary else message[:200].decode("utf-8", "replace")
            raise RuntimeError(
                f"{self.source}: request {request_id}: a message the contract does not describe "
                f"({error}): {shown}"
            ) from error
        if isinstance(result, _PhasorsResponseLike):
            record = result.msg
            if record.ts.tzinfo is not timezone.utc:
                record.ts = ensure_utc(record.ts)
            return record
        if isinstance(result, _ErrorResponseLike):
            raise RuntimeError(f"{self.source}: request {request_id} failed at the service: {result.msg.message}")
        return None


    def _columns(self, record: _PhasorsDataLike, layouts: _Layouts) -> Columns:
        """A record as its time, its values and, when it is new, its layout."""
        count = record.len
        fields = (
            record.station,
            record.phasor,
            record.voltage,
            record.freq,
            record.rocof,
            record.mag,
            record.ang,
        )
        if any(len(values) != count for values in fields):
            raise RuntimeError(
                f"{self.source}: timestamp {record.ts} declares {count} phasors "
                "but its fields have different lengths"
            )

        # Each row is f, df, then its magnitude and angle: the arrays are interleaved
        # by slices, which run in C, where a loop over the rows is a Python step for each value.
        values: list[float | None] = [0.0] * (_PER_ROW * count)
        values[0::_PER_ROW] = record.freq
        values[1::_PER_ROW] = record.rocof
        values[2::_PER_ROW] = [mag / 1_000.0 if voltage else mag for voltage, mag in zip(record.voltage, record.mag)]  # V to kV
        values[3::_PER_ROW] = record.ang
        return ensure_utc(record.ts), values, layouts.rows_for(record)


    def _to_frame(self, timestamp: datetime, values: list[float | None], header: PmuHeader) -> PmuFrame:
        # Not validated again: the values were made with the header's rows, so they are as many as its
        # columns, and the checks of a model run for every frame, 50 a second a stream.
        return PmuFrame.model_construct(timestamp=timestamp, mRID=self.source, header=header, values=values)


    def _frame(self, record: _PhasorsDataLike, rate: float) -> PmuFrame:
        timestamp, values, layout = self._columns(record, _Layouts())
        assert layout is not None  # the first record of its own stream
        return self._to_frame(timestamp, values, _header(layout, rate))



def _data_rate(timestamps: list[_PhasorsDataLike]) -> float | None:
    """Frames per second, from the closest pair of consecutive timestamps; ``None`` with fewer
    than two. Three significant figures, so a little jitter in the service's clock still reads
    as 50 Hz."""
    spacings = [
        (later.ts - earlier.ts).total_seconds()
        for earlier, later in itertools.pairwise(timestamps)
        if later.ts > earlier.ts
    ]
    return float(f"{1 / min(spacings):.3g}") if spacings else None


def _instant(value: str) -> datetime:
    return ensure_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
