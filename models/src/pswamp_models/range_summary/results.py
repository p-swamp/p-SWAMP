# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""``RangeSummaryResult`` (topic ``range.summary.result``): the answer to a ``SummarizeRangeCommand``."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from ..common import Field
from ..common.results import ResultEnvelope

__all__ = ["RangeSummary", "RangeSummaryResult"]


class RangeSummary(BaseModel):
    source: str = Field(description="The recording summarized: a history source of the pipeline.", example="sample")
    start: datetime = Field(description="The range summarized: inclusive start, UTC.", example="2026-03-14T09:26:40Z")
    end: datetime = Field(description="Exclusive end, UTC.", example="2026-03-14T09:26:50Z")
    frames: int = Field(description="Frames in the range.", example=200)
    min_frequency_hz: float = Field(description="Lowest frequency of any station in the range.", example=49.912)
    max_frequency_hz: float = Field(description="Highest frequency of any station in the range.", example=50.004)
    mean_frequency_hz: float = Field(description="Mean frequency over the stations and the range.", example=49.981)


class RangeSummaryResult(ResultEnvelope[RangeSummary]):
    __example__ = {"app": {"name": "range-summary"}, "request_id": "5d0c8a3f1e2b4c6d9a7e0f1b2c3d4e5f"}

    version: Literal["v2"] = "v2"
