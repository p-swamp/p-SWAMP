# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""``FrameStatsResult`` (topic ``frame.stats.result``): the statistics of one frame."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from ..common import Field
from ..common.results import ResultEnvelope

__all__ = ["FrameStats", "FrameStatsResult"]


class FrameStats(BaseModel):
    """The statistics of one instant."""

    n_stations: int = Field(description="Stations with a frequency value in this frame.", example=4)
    mean_frequency_hz: float | None = Field(description="Mean of the stations' frequencies.", example=49.998)
    min_frequency_hz: float | None = Field(description="Lowest of the stations' frequencies.", example=49.996)
    max_frequency_hz: float | None = Field(description="Highest of the stations' frequencies.", example=50.001)
    angle_spread_deg: float | None = Field(description="Largest minus smallest voltage angle.", example=12.4)
    mean_voltage_kv: float | None = Field(description="Mean of the stations' voltage magnitudes.", example=402.3)


class FrameStatsResult(ResultEnvelope[FrameStats]):
    version: Literal["v1"] = "v1"
