# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""``ResultEnvelope``: what a module publishes.

A module subclasses the envelope with its own result body, and **that
subclass's name is its topic**::

    class FrameStats(BaseModel): ...
    class FrameStatsResult(ResultEnvelope[FrameStats]): ...   # topic frame.stats.result

This is the desktop package's ``{time_stamp, info, parameters, result}``
convention as a model.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, ClassVar, Generic, Literal, TypeVar

from pydantic import BaseModel

from .data_model import DataModel
from .examples import Field

__all__ = ["AppIdentity", "ResultEnvelope"]


class AppIdentity(BaseModel):
    """Which module instance produced a result."""

    name: str = Field(description="The module's name.", example="frame-stats")
    uuid: str = Field(description="This instance's id.", example="b1946ac92492d2347c6235b4d2611184")


T = TypeVar("T", bound=BaseModel)


class ResultEnvelope(DataModel, Generic[T]):
    """A module's result body, with where and when it came from."""

    recordable: ClassVar[bool] = True
    version: Literal["v1"] = "v1"
    timestamp: datetime = Field(description="The instant the result is about.")
    app: AppIdentity = Field(description="The module instance that produced the result.")
    parameters: dict[str, Any] = Field(default_factory=dict, description="The module's settings.", example={})
    request_id: str | None = Field(default=None, description="Set when this result answers a command.")
    result: T = Field(description="The result body: what the module found.")
