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
    country: list[str]  # 2 letter country codes
    pmu    : list[int]
    peer   : list[str]  # 2-3 letter, 1 digit peer codes
    kv_feed: list[int]  # 420, 300, 132 etc.
    phase  : list[int]  # 1/2/3
    # data
    freq : list[float]  # duplicated for every phasor within the same station
    rocof: list[float]  # duplicated for every phasor within the same station
    v_mag: list[float]  # volts, phase to neutral
    i_mag: list[float]  # amps
    v_ang: list[float]  # degrees +/- 180
    i_ang: list[float]  # degrees +/- 180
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
        """One record holding three phase rows for each of ``station_ids``, in order.

        Ids are ``"<country> <pmu number>"``. The two base stations keep fixed
        peers and offsets; any other id gets them derived from its number.
        """
        phases = (1, 2, 3)
        # Per-phase base angle of a balanced three-phase set.
        base_angles = {1: -80.0, 2: 160.0, 3: 40.0}
        known = {
            "NO 12345": ("Ba1",  0.0, 420),
            "NO 54321": ("Ab3", 17.0, 132),
        }
        msg = PhasorsData(
            ts=ts,
            len=0,
            country=[],
            pmu    =[],
            peer   =[],
            kv_feed=[],
            phase  =[],
            freq   =[],
            rocof  =[],
            v_mag  =[],
            i_mag  =[],
            v_ang  =[],
            i_ang  =[],
        )
        for station_id in station_ids:
            country, _, number = station_id.partition(" ")
            pmu = int(number)
            peer, offset, kv_feed = known.get(
                station_id,
                (f"{chr(65 + pmu % 26)}{chr(97 + pmu // 26 % 26)}{pmu % 10}", float(pmu % 100), 300),
            )
            freq  = _sine_at(ts, center=50.0, amplitude=0.1 , period_seconds=60.0, phase=offset)
            rocof = _sine_at(ts, center= 0.0, amplitude=0.02, period_seconds=10.0, phase=offset)
            for p in phases:
                msg.country.append(country)
                msg.pmu    .append(pmu)
                msg.freq   .append(freq)
                msg.rocof  .append(rocof)
                msg.peer   .append(peer)
                msg.kv_feed.append(kv_feed)
                msg.phase  .append(p)
                msg.v_mag  .append(_sine_at(ts, center=kv_feed * _V_PER_KV_PHASE_TO_NEUTRAL, amplitude=5_000.0, period_seconds=300.0, phase=0.2 * (p - 1) +       offset))
                msg.i_mag  .append(_sine_at(ts, center=                                10.0, amplitude=    0.2, period_seconds= 45.0, phase=0.2 * (p - 1) + 0.6 + offset))
                msg.v_ang  .append(_normalize_angle(base_angles[p] + _sine_at(ts, center=0.0, amplitude=2.0, period_seconds=600.0, phase=0.2 * (p - 1) + 0.1 + offset)))
                msg.i_ang  .append(_normalize_angle(base_angles[p] + _sine_at(ts, center=0.0, amplitude=5.0, period_seconds=120.0, phase=0.2 * (p - 1) + 0.7 + offset)))
        msg.len = len(msg.phase)
        return PhasorsResponse(
            mrid = request_id,
            v    = 1,
            ts   = datetime.now(),
            seq  = seq,
            kind = "timestamp",
            msg  = msg,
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


def _sine_at(
    ts: datetime,
    center: float,
    amplitude: float,
    period_seconds: float,
    phase: float = 0.0,
) -> float:
    t = ts.timestamp()

    return center + amplitude * math.sin(
        2 * math.pi * t / period_seconds + phase
    )


def _normalize_angle(angle: float) -> float:
    return (angle + 180.0) % 360.0 - 180.0


RemoteDataLine = Annotated[PhasorsResponse | EndResponse | ErrorResponse, Field(discriminator="kind")]
RESULT_ADAPTER: TypeAdapter[RemoteDataLine] = TypeAdapter(RemoteDataLine)
