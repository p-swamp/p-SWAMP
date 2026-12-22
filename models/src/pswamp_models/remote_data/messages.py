# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""The two shapes of the remote data contract (doc/remote-data-integration-contract.md).

``RemoteDataQuery`` is what the client POSTs to ``/v1/phasors``.
``RemoteDataResult`` is one message of the streamed response (an NDJSON line, or a
length-prefixed MessagePack map with the same keys): a ``timestamp``
message per timestamp, each holding every station's phasors as parallel arrays,
closed by exactly one ``end`` (or ``error``) message. The
response's status is sent before the first record, so the body is where a
failure part way, or the difference between "done" and "the connection
broke", is said.
"""

from __future__ import annotations

import functools
from datetime import datetime
from typing import Annotated, Literal
import math

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    TypeAdapter,
)

from ..common.utc import ensure_utc

__all__ = [
    "RemoteDataQuery",
    "RemoteDataResult",
    "ApiModel",
    "PhasorsResponse",
    "PhasorsData",
    "EndResponse",
    "EndMessage",
    "ErrorResponse",
    "ErrorMessage",
    "RESULT_ADAPTER",
]


#: Phase-to-neutral volts per kV of nominal (line-to-line) voltage.
_V_PER_KV_PHASE_TO_NEUTRAL = 1_000.0 / math.sqrt(3)
# Per phase: its phase shift, and the base angle of a balanced three-phase set.
_PHASE_SHIFTS = tuple((0.2 * phase, angle) for phase, angle in enumerate((-80.0, 160.0, 40.0)))
#: Phase rows per station: a voltage and a current for each phase.
_PHASES = len(_PHASE_SHIFTS)
_ROWS_PER_STATION = 2 * _PHASES
_KNOWN_STATIONS = {
    "NO 12345": ("Ba1",  0.0, 420),
    "NO 54321": ("Ab3", 17.0, 132),
}

class RemoteDataQuery(BaseModel):
    """A range query: the timestamp records in ``[start, end)``; a null bound is
    open. With ``limit``, only the first ``limit`` of them: a page."""

    version : Literal["v1"] = "v1"
    stations: list[str] | None = Field(default=None, min_length=1, description="Non-empty list of station IDs; null is all stations")
    start   : datetime  | None = Field(default=None, description="Inclusive start; null is open.")
    end     : datetime  | None = Field(default=None, description="Exclusive end; null is open.")
    limit   : int       | None = Field(default=100000, ge=1, description="At most this many timestamp records (each holding every station's phasor rows), the first in the range; null is all.")

    @field_validator("start", "end")
    @classmethod
    def _utc(cls, value: datetime | None) -> datetime | None:
        return None if value is None else ensure_utc(value)


class ApiModel(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True,
        extra="forbid",
    )


class RemoteDataResult(ApiModel):
    """One line of a query's response: ``timestamp``, ``end`` or ``error``."""
    mrid: str = Field(validation_alias="mRID", serialization_alias="mRID")
    v: Literal[1]
    ts: datetime
    seq: int | None = None

    def to_line(self) -> bytes:
        """One NDJSON line, newline included."""
        return self.model_dump_json(by_alias=True).encode() + b"\n"


class PhasorsData(ApiModel):
    # meta
    ts     : datetime   # timestamp of all the records witch the data is grouped by
    len    : int
    station: list[str]  # the station's id, like "NO 12345"
    phasor : list[str]  # the phasor's label, like "420_St1_I_L1"
    voltage: list[bool] # true if voltage, false if current
    # data
    freq : list[float]  # frequency, duplicated for every phasor within the same station
    rocof: list[float]  # rate of frequency change,duplicated for every phasor within the same station
    mag  : list[float]  # amps or volts phase to neutral
    ang  : list[float]  # degrees +/- 180
class PhasorsResponse(RemoteDataResult):
    kind: Literal["timestamp"]
    msg: PhasorsData

    @staticmethod
    def test_record(
        request_id: str,
        ts: datetime,
        seq: int,
        station_ids: list[str],
    ) -> PhasorsResponse:
        """One record holding a voltage and a current row for each phase of each of
        ``station_ids``, in order: ``U_L1``, ``I_L1``, ``U_L2``, ``I_L2``, ``U_L3``, ``I_L3``.

        Ids are ``"NO <pmu number>"``. The two base stations keep fixed
        peers and offsets; any other id gets them derived from its number.
        """
        sin = math.sin
        # ``2 * pi * t``, the same for every value of the record.
        w = 2 * math.pi * ts.timestamp()
        count = len(station_ids)
        rows = _ROWS_PER_STATION * count
        stations, peers, offsets, kv_feeds, centers = zip(*map(_station, station_ids)) if count else ((),) * 5

        def spread(per_station: list) -> list:
            """Each station's value repeated for its rows."""
            column = [None] * rows
            for row in range(_ROWS_PER_STATION):
                column[row::_ROWS_PER_STATION] = per_station
            return column

        phasor, mag, ang = ([None] * rows for _ in range(3))
        step = _ROWS_PER_STATION
        for phase, (shift, base_angle) in enumerate(_PHASE_SHIFTS):
            u, i = 2 * phase, 2 * phase + 1  # the rows of the phase's voltage and current
            phasor[u::step] = [f"{kv}_{peer}_U_L{phase + 1}" for kv, peer in zip(kv_feeds, peers)]
            phasor[i::step] = [f"{kv}_{peer}_I_L{phase + 1}" for kv, peer in zip(kv_feeds, peers)]
            mag[u::step] = [c + 5_000.0 * sin(w / 300.0 + (shift + o)      ) for c, o in zip(centers, offsets)]
            mag[i::step] = [10.0 + 0.2  * sin(w / 45.0  + (shift + 0.6 + o)) for o    in offsets              ]
            ang[u::step] = [_normalize_angle(base_angle + (0.0 + 2.0 * sin(w / 600.0 + (shift + 0.1 + o)))) for o in offsets]
            ang[i::step] = [_normalize_angle(base_angle + (0.0 + 5.0 * sin(w / 120.0 + (shift + 0.7 + o)))) for o in offsets]
        return PhasorsResponse(
            mrid = request_id,
            v    = 1,
            ts   = datetime.now(),
            seq  = seq,
            kind = "timestamp",
            msg  = PhasorsData.model_construct(
                ts     =ts,
                len    =rows,
                station=spread(list(stations)),
                phasor =phasor,
                voltage=[True, False] * (_PHASES * count),
                freq   =spread([50.0 + 0.1 * sin(w / 60.0 + o) for o in offsets]),
                rocof  =spread([0.0 + 0.02 * sin(w / 10.0 + o) for o in offsets]),
                mag    =mag,
                ang    =ang,
            ),
        )


class EndMessage(ApiModel):
    count: int
class EndResponse(RemoteDataResult):
    kind: Literal["end"]
    msg: EndMessage


class ErrorMessage(ApiModel):
    message: str
class ErrorResponse(RemoteDataResult):
    kind: Literal["error"]
    msg: ErrorMessage


@functools.lru_cache(maxsize=None)
def _station(station_id: str) -> tuple[int, str, float, int, float]:
    """What a test station's rows hold apart from the time: pmu number, peer,
    phase offset, kV and the centre of its voltage."""
    id_num = int(station_id.rpartition(" ")[2])
    peer, offset, kv_feed = _KNOWN_STATIONS.get(
        station_id,
        (f"{chr(65 + id_num % 26)}{chr(97 + id_num // 26 % 26)}{id_num % 10}", float(id_num % 100), 300),
    )
    return station_id, peer, offset, kv_feed, kv_feed * _V_PER_KV_PHASE_TO_NEUTRAL


def _normalize_angle(angle: float) -> float:
    return (angle + 180.0) % 360.0 - 180.0


RemoteDataLine = Annotated[PhasorsResponse | EndResponse | ErrorResponse, Field(discriminator="kind")]
RESULT_ADAPTER: TypeAdapter[RemoteDataLine] = TypeAdapter(RemoteDataLine)
