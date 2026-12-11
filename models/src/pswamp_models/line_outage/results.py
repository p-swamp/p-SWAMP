"""``LineOutageResult``: the Line outage module's result, one per evaluation."""

from typing import Literal

from pydantic import BaseModel

from ..common import AppStatus, ResultEnvelope
from ..common import Field

__all__ = ["LineOutageBody", "LineOutageChange", "LineOutageResult", "MeasuredCurrent"]


class MeasuredCurrent(BaseModel):
    """One current magnitude column of the stream: where it is measured."""

    station: str = Field(description="The station (PMU) it is measured at.")
    channel: str = Field(description="Its channel: the branch it measures, as the stream names it.")
    analog: str | None = Field(
        default=None,
        description="The CIM Analog it measures (the frame's PmuHeader.analog), when the stream says.",
    )


class LineOutageChange(BaseModel):
    kind: Literal["disconnect", "connect"] = Field(
        description="'disconnect': these currents fell below the threshold; 'connect': they came back."
    )
    currents: list[MeasuredCurrent] = Field(description="The currents that changed together.")


class LineOutageBody(BaseModel):
    changes: list[LineOutageChange] = Field(
        description="What changed since the last evaluation; empty when nothing did.",
        example=[
            {
                "kind": "disconnect",
                "currents": [
                    {
                        "station": "Alpha_400",
                        "channel": "I_Alpha-Gamma_400_kV_line",
                        "analog": "3f5e0000-0000-4000-8000-000000000122",
                    },
                ],
            },
        ],
    )
    disconnected: list[MeasuredCurrent] = Field(
        description="Every current carrying none now, whether it changed at this evaluation or before.",
        example=[
            {
                "station": "Alpha_400",
                "channel": "I_Alpha-Gamma_400_kV_line",
                "analog": "3f5e0000-0000-4000-8000-000000000122",
            },
        ],
    )
    status: AppStatus = Field(description="'Alert' while any current carries none, 'OK' otherwise.", example="Alert")


class LineOutageResult(ResultEnvelope[LineOutageBody]):
    __example__ = {"app": {"name": "line-outage"}}

    version: Literal["v1"] = "v1"
