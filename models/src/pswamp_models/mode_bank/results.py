"""``ModeBankResult``: the mode bank module's result, after each update of the bank, and whenever a
mode's alarm level changes.

A value that cannot be computed (NaN or infinite: the mode shape at a channel never estimated) is
``null``.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from ..common import AppStatus, ResultEnvelope
from ..common import Field
from ..n4sid import ModeChannel

__all__ = ["BankMode", "ModeBankBody", "ModeBankEvent", "ModeBankResult"]


class BankMode(BaseModel):
    """One mode of the bank: a cluster of N4SID estimates, with an identity that persists."""

    id: int = Field(description="The mode's id: kept while the bank follows the mode, never reused.")
    frequency_hz: float = Field(description="Median frequency of its cluster [Hz].")
    damping: float | None = Field(description="Median damping ratio of its latest estimates (0.05 is 5 %).")
    shape_magnitude: list[float | None] = Field(
        description="Mode shape: magnitude per channel, largest 1, in the order of `channels`; null where never estimated."
    )
    shape_angle_deg: list[float | None] = Field(
        description="Mode shape: angle per channel [deg], in the order of `channels`; null where never estimated."
    )
    active: bool = Field(description="Found at the latest update; a dormant mode (false) keeps its latest values.")
    tentative: bool = Field(
        description="Found only from the latest seconds of estimates, not yet over the whole horizon. "
        "Its damping is biased low, so it gives at most an Alert."
    )
    first_seen: datetime = Field(description="When the mode was first found.")
    last_seen: datetime = Field(description="When the mode was last found.")
    excitation: float | None = Field(
        description="|z|: the mode's oscillation amplitude now, at the channel where it is largest [Hz], from the "
        "excitation Kalman filter."
    )
    level: AppStatus = Field(
        description="The mode's alarm level: 'Emergency' when it is excited and damped below the emergency damping, "
        "'Alert' below the alert damping, 'OK' otherwise."
    )


class ModeBankEvent(BaseModel):
    kind: Literal["new", "tentative", "confirmed", "revived", "dormant", "removed"] = Field(
        description="'new': a mode found over the horizon; 'tentative': one found from the latest seconds only; "
        "'confirmed': a tentative mode found over the horizon; 'revived': a dormant mode found again; "
        "'dormant': a mode not found; 'removed': a mode dropped from the bank."
    )
    mode_id: int = Field(description="The mode it happened to (BankMode.id).")


class ModeBankBody(BaseModel):
    header_id: str = Field(description="The layout the bank follows (PmuHeader.header_id).", example="fa3f8ff01947")
    channels: list[ModeChannel] = Field(
        description="The frequency columns of that layout, as the mode shapes follow; `used` is whether each "
        "is in the excitation filter.",
        example=[
            {"station": "Alpha_400", "channel": "f", "analog": "3f5e0000-0000-4000-8000-000000000102", "used": True},
            {"station": "Beta_400", "channel": "f", "analog": "3f5e0000-0000-4000-8000-000000000112", "used": True},
            {"station": "Gamma_400", "channel": "f", "analog": "3f5e0000-0000-4000-8000-000000000132", "used": True},
            {"station": "Gamma_132", "channel": "f", "analog": "3f5e0000-0000-4000-8000-000000000142", "used": True},
        ],
    )
    modes: list[BankMode] = Field(
        description="Every mode in the bank, active and dormant, by id.",
        example=[
            {
                "id": 3,
                "frequency_hz": 0.62,
                "damping": 0.041,
                "shape_magnitude": [1.0, 0.83, 0.41, 0.39],
                "shape_angle_deg": [0.0, -12.5, 171.2, 169.8],
                "active": True,
                "tentative": False,
                "first_seen": "2026-03-14T09:21:10Z",
                "last_seen": "2026-03-14T09:26:53Z",
                "excitation": 0.0019,
                "level": "Alert",
            },
        ],
    )
    events: list[ModeBankEvent] = Field(
        description="What changed in the bank at this update; empty between updates.",
        example=[{"kind": "confirmed", "mode_id": 3}],
    )
    status: AppStatus = Field(description="The highest alarm level of any mode.", example="Alert")


class ModeBankResult(ResultEnvelope[ModeBankBody]):
    __example__ = {"app": {"name": "mode-bank"}}

    version: Literal["v1"] = "v1"
