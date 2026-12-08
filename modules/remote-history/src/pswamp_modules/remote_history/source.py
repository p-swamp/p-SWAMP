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

- ``acoverage`` is ``GET /v1/coverage``.
- ``aread`` is ``POST /v1/queries``, targeting ``PAGE`` station records and
  finishing the final timestamp: records arrive as streamed NDJSON, read a
  line at a time as the player pulls them. A full page is followed by the next,
  from the instant after its last record, so a range of months is many small
  queries and a gap of weeks costs none. The connection paces the service, and
  closing the stream early (a seek) closes the connection, which is the
  service's cue to stop.
- ``TIMEOUT`` bounds the wait for a response to start and for the lines of each
  stream chunk;
  a paused replay reads nothing and is not timed out.
- ``COVERAGE_TIMEOUT`` bounds the coverage call, which a seek and a switch
  to this source wait on.

Written as async code, because the data is: a script calls the synchronous
``read`` and ``coverage``, which drive these on a private event loop. A client
is made per call (one ``aread``, all its pages) and closed at its end (an
``httpx`` connection pool belongs to the loop it was made in, and each of those
calls may run in its own), unless ``http_client`` supplies one, as the tests do.
"""

from __future__ import annotations

import asyncio
import cmath
import collections
import contextlib
import itertools
import math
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
from pswamp_models.remote_data import Phasor, RecordMessage, RemoteDataQuery
from pswamp_models.remote_data.messages import EndResponse, ErrorResponse, RecordResponse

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
_Phasor     = struct_type(Phasor)
_Record     = struct_type(RecordMessage)
_RecordLine = struct_type(RecordResponse, exclude=_ENVELOPE, tag_field="kind")
_EndLine    = struct_type(EndResponse   , exclude=_ENVELOPE, tag_field="kind")
_ErrorLine  = struct_type(ErrorResponse , exclude=_ENVELOPE, tag_field="kind")

_LINE = msgspec.json.Decoder(_RecordLine | _EndLine | _ErrorLine)


# The summaries below take either, by attribute: what is read off the wire, and the models.
PhasorLike = Phasor | _Phasor
RecordLike = RecordMessage | _Record


#: What each station contributes to a frame: (measurement, unit).
_STATION_COLUMNS = (
    ("f"    , "Hz"  ),
    ("df"   , "Hz/s"),
    ("P"    , "MW"  ),
    ("Q"    , "Mvar"),
    ("v_dev", "%"   ),
    ("VUF"  , "%"   ),
)

#: Where each phase's angle sits relative to L1 in the service's data: L2 lags L1 by 120
#: degrees, L3 leads it by 120 (the usual positive sequence).
_PHASE_OFFSET_DEG = {"L1": 0.0, "L2": -120.0, "L3": 120.0}


def _voltage_groups(phasors: list[PhasorLike]) -> list[tuple[int, dict[str, PhasorLike]]]:
    """The voltage phasors by station, level and bank: ``(kv, {phase: phasor})`` each."""
    groups: dict[tuple, tuple[int, dict[str, PhasorLike]]] = {}
    for phasor in phasors:
        if phasor.kind == "U":
            groups.setdefault((phasor.station, phasor.kv, phasor.bank), (phasor.kv, {}))[1][phasor.phase] = phasor
    return list(groups.values())


def _sequences(group: dict[str, PhasorLike]) -> tuple[complex, complex] | None:
    """The positive and the negative sequence phasor (V, phase to neutral) of a complete
    group, with the service's phase rotation as the positive one; ``None`` if a phase is missing."""
    if group.keys() != _PHASE_OFFSET_DEG.keys():
        return None
    positive = negative = 0j
    for phase, phasor in group.items():
        if phasor.magnitude is None or phasor.angle is None:
            return None
        voltage = cmath.rect(phasor.magnitude, math.radians(phasor.angle))
        shift = cmath.rect(1.0, math.radians(_PHASE_OFFSET_DEG[phase]))
        positive += voltage / shift
        negative += voltage * shift
    return positive / 3, negative / 3


def _voltage_unbalance(phasors: list[PhasorLike]) -> float | None:
    """Percent: negative-sequence over positive-sequence voltage; the worst of the levels."""
    ratios = []
    for _, group in _voltage_groups(phasors):
        sequences = _sequences(group)
        if sequences is not None and abs(sequences[0]) > 0:
            ratios.append(abs(sequences[1]) / abs(sequences[0]) * 100)
    return max(ratios, default=None)


def _voltage_deviation(phasors: list[PhasorLike]) -> float | None:
    """Percent by which a voltage magnitude (V, phase to neutral) misses the nominal
    ``kv / sqrt(3)`` of its level; the one furthest off, with its sign."""
    return max(
        ((phasor.magnitude / (phasor.kv * 1000 / math.sqrt(3)) - 1) * 100
         for phasor in phasors if phasor.kind == "U" and phasor.kv > 0 and phasor.magnitude is not None),
        key=abs,
        default=None,
    )


def _feeder_flows(phasors: list[PhasorLike]) -> list[tuple[float, float]]:
    """Three-phase active (W) and reactive (var) power of each feeder, as ``(P, Q)``.

    A feeder is the current phasors of one station, level and bank whose names differ only
    by phase. Each current is paired with the voltage phasor of the same station, level and
    phase (the first, if several) to give that phase's complex power ``S = V * conj(I)``, so
    ``P = V I cos(a)`` and ``Q = V I sin(a)`` with ``a`` the voltage angle minus the current
    angle. A feeder's power is the sum over its phases; a current with no voltage is skipped.
    """
    voltage_of: dict[tuple[str, int, str], PhasorLike] = {}
    for phasor in phasors:
        if phasor.kind == "U" and phasor.magnitude is not None and phasor.angle is not None:
            voltage_of.setdefault((phasor.station, phasor.kv, phasor.phase), phasor)

    power_of: dict[tuple, complex] = {}  # feeder -> complex power in VA
    for current in phasors:
        if current.kind != "I" or current.magnitude is None or current.angle is None:
            continue
        voltage = voltage_of.get((current.station, current.kv, current.phase))
        if voltage is None or voltage.magnitude is None or voltage.angle is None:
            continue
        feeder = (current.station, current.kv, current.bank, current.name.removesuffix(f"_{current.phase}"))
        phase_power = cmath.rect(
            voltage.magnitude * current.magnitude,
            math.radians(voltage.angle - current.angle),
        )
        power_of[feeder] = power_of.get(feeder, 0j) + phase_power

    return [(power.real, power.imag) for power in power_of.values()]


def _through(flows: list[float]) -> float:
    """What passes a station: the larger of what its feeders bring in and what they take
    out. Which direction is positive does not matter."""
    return max(sum(f for f in flows if f > 0), -sum(f for f in flows if f < 0))


def _power(phasors: list[PhasorLike]) -> tuple[float | None, float | None]:
    """Active (MW) and reactive (Mvar) power through the station; ``None`` without a feeder."""
    flows = _feeder_flows(phasors)
    if not flows:
        return None, None
    return _through([active for active, _ in flows]), _through([reactive for _, reactive in flows])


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
        EnvSetting("PAGE", "Records per query; a full page is followed by the next", default="30000", kind="int"),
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
        window = TimeRange(start, end)
        request_id = uuid4().hex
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
                # aclosing: a stream closed early (a seek) closes this page's connection at once.
                async with contextlib.aclosing(self._groups(http, page_id, query)) as groups:
                    async for records in groups:
                        received += len(records)
                        timestamp = records[0].ts
                        if last is not None and timestamp < last:
                            raise RuntimeError(f"{self.source}: records are not in timestamp order")
                        last = timestamp
                        if wanted.contains(timestamp):
                            yield self._frame(records, rate)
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
            groups: list[list[_Record]] = []
            async with self._http() as http:
                query = RemoteDataQuery(limit=self.page)
                async with contextlib.aclosing(self._groups(http, f"{uuid4().hex}.rate", query)) as stream:
                    async for records in stream:
                        groups.append(records)
                        if len(groups) >= _RATE_PROBE:
                            break
            self.rate = _data_rate(groups)
        return self.rate or _CONTRACT_RATE


    async def _groups(
        self,
        http: Any,
        request_id: str,
        query: RemoteDataQuery,
    ) -> AsyncIterator[list[_Record]]:
        """One page as the records of each timestamp, finishing the last timestamp even if it
        exceeds the limit. The lines are decoded by msgspec into the fields the source uses, with
        no model per record: the service is trusted for what the fields mean, and a line that does
        not fit what is read of it fails the stream.

        ``TIMEOUT`` bounds the lines of one timestamp (a frame), not each line: arming it per
        line was a noticeable part of the cost of reading. It never spans a ``yield``, which a
        paused replay may hold for as long as it likes."""
        request = http.build_request(
            "POST", "/v1/queries", json=query.model_dump(mode="json"),
            headers={"x-request-id": request_id}, timeout=httpx.Timeout(self.timeout, read=None)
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
            chunks = response.aiter_bytes()
            ready: collections.deque[bytes] = collections.deque()  # whole lines, not yet read
            pending = b""  # the start of a line whose end has not arrived
            exhausted = False
            sent = 0
            carried: _Record | None = None  # the first record of the next timestamp
            finished = False
            while not finished:
                group: list[_Record] = [] if carried is None else [carried]
                sent += len(group)
                carried = None
                async with asyncio.timeout(self.timeout):
                    while True:
                        # Lines are cut here out of the chunks as they arrive (one chunk may hold
                        # several lines, or end in the middle of one), which is cheaper than
                        # httpx's text decoding and line splitting: the lines go to msgspec as bytes.
                        while not ready:
                            if exhausted:
                                raise RuntimeError(f"{self.source}: the answer to request {request_id} stopped without an end line")
                            try:
                                chunk = await anext(chunks)
                            except StopAsyncIteration:
                                exhausted = True
                                ready.append(pending)  # a last line with no newline
                                pending = b""
                                continue
                            *complete, pending = (pending + chunk).split(b"\n")
                            ready.extend(complete)
                        line = ready.popleft()
                        if not line.strip():
                            continue
                        record = self._parse(line, request_id)
                        if record is None:  # the end line
                            finished = True
                            break
                        if group and record.ts != group[0].ts:
                            if query.limit is not None and sent >= query.limit:
                                finished = True  # the service ignored the limit
                            else:
                                carried = record
                            break
                        group.append(record)
                        sent += 1
                if group:
                    yield group
        finally:
            await response.aclose()  # closing early closes the connection: the service stops


    def _parse(self, line: bytes, request_id: str) -> _Record | None:
        """A record line as a ``_Record``; ``None`` for the end line; an error line fails the stream."""
        try:
            result = _LINE.decode(line)
        except msgspec.DecodeError as error:
            raise RuntimeError(
                f"{self.source}: request {request_id}: a line the contract does not describe "
                f"({error}): {line[:200].decode('utf-8', 'replace')}"
            ) from error
        if isinstance(result, _RecordLine):
            record = result.msg
            if record.ts.tzinfo is not timezone.utc:
                record.ts = ensure_utc(record.ts)
            return record
        if isinstance(result, _ErrorLine):
            raise RuntimeError(f"{self.source}: request {request_id} failed at the service: {result.msg.message}")
        return None


    def _frame(self, records: list[RecordLike], rate: float) -> PmuFrame:
        measurements = [m for m, _ in _STATION_COLUMNS]
        units = [u for _, u in _STATION_COLUMNS]
        station: list[str] = []
        values: list[float | None] = []
        seen: set[str] = set()
        for record in records:
            if record.id in seen:
                raise RuntimeError(f"{self.source}: duplicate station {record.id!r} at {record.ts}")
            seen.add(record.id)
            phasors = [phasor for phasor in record.phasors if phasor.magnitude is not None and phasor.magnitude > 0]
            active, reactive = _power(phasors)
            station.extend([record.id] * len(_STATION_COLUMNS))
            values.extend([
                record.frequency,  # Hz
                record.rocof,      # Hz/s
                None if active   is None else active   / 1e6,  # MW
                None if reactive is None else reactive / 1e6,  # Mvar
                _voltage_deviation(phasors),  # %
                _voltage_unbalance(phasors),  # %
            ])
        return PmuFrame(
            timestamp=ensure_utc(records[0].ts), mRID=self.source,
            header=PmuHeader(
                station=station,
                channel=measurements * len(records),
                measurement=measurements * len(records),
                units=units * len(records),
                data_rate=rate,
            ),
            values=values,
        )


def _data_rate(groups: list[list[_Record]]) -> float | None:
    """Frames per second, from the closest pair of consecutive timestamps; ``None`` with fewer
    than two. Three significant figures, so a little jitter in the service's clock still reads
    as 50 Hz."""
    spacings = [
        (later[0].ts - earlier[0].ts).total_seconds()
        for earlier, later in itertools.pairwise(groups)
        if later[0].ts > earlier[0].ts
    ]
    return float(f"{1 / min(spacings):.3g}") if spacings else None


def _instant(value: str) -> datetime:
    return ensure_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
