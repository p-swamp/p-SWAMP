# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""``PlayerStatus``: what a run's player is doing."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from ..common import Field
from ..common.data_model import DataModel

__all__ = ["PlayerStatus"]


class PlayerStatus(DataModel):
    """Where a run's player is and what it can do. A page renders its controls
    from this, so it never shows a button that would be refused."""

    version: Literal["v1"] = "v1"
    timestamp: datetime = Field(description="When the status was taken, wall clock.")
    mode: Literal["live", "replay"] = Field(
        description="'replay' paces a recording; 'live' follows a live source and has no controls.",
        example="replay",
    )
    source: str = Field(description="The active source.", example="sample")
    sources: list[str] = Field(
        description="Every source the player can switch to, in declared order.",
        example=["sample", "remote", "live"],
    )
    cursor: datetime | None = Field(
        description="The instant of the last frame played.",
        example="2026-03-14T09:26:52.980000Z",
    )
    speed: float = Field(description="Speed multiplier; 1 is real time.", example=1.0)
    paused: bool = Field(description="The replay is paused (a live source is never paused).", example=False)
    loop: bool = Field(description="The replay starts over at the end of the recording.", example=True)
    ended: bool = Field(description="The replay reached its end and stopped.", example=False)
    can_seek: bool = Field(description="Seek, step and speed apply (replay mode).", example=True)
    coverage_start: datetime | None = Field(
        description="Start of the recording; null when live.",
        example="2026-03-14T09:26:40Z",
    )
    coverage_end: datetime | None = Field(
        description="Exclusive end of the recording; null when live.",
        example="2026-03-14T09:26:55Z",
    )
    range_end: datetime | None = Field(
        default=None, description="Exclusive end of a chunk being played; null otherwise."
    )
    error: str | None = Field(
        default=None, description="Why the stream stopped, when a provider failed; null otherwise."
    )
