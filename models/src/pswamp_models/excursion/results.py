# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""``ExcursionResult`` (topic ``excursion.result``): is the mean frequency in its band."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from ..common import Field
from ..common.results import ResultEnvelope

__all__ = ["Excursion", "ExcursionResult"]


class Excursion(BaseModel):
    in_band: bool = Field(description="The mean frequency is within the band.", example=False)
    deviation_hz: float | None = Field(description="Mean frequency minus nominal.", example=-0.132)
    band_hz: float = Field(description="How far from nominal still counts as in band.", example=0.1)
    excursions: int = Field(description="Excursions out of the band seen so far.", example=2)
    auto_pause: bool = Field(description="The player is paused when the frequency leaves the band.", example=True)


class ExcursionResult(ResultEnvelope[Excursion]):
    __example__ = {"app": {"name": "excursion"}, "parameters": {"band_hz": 0.1, "nominal_hz": 50.0}}

    version: Literal["v1"] = "v1"
