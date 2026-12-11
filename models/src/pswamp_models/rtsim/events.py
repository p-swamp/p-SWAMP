# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""``SimEvent``: something happened in the live simulation that a person should hear of."""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar, Literal

from ..common import Field
from ..common.data_model import DataModel

__all__ = ["SimEvent"]


class SimEvent(DataModel):
    """A disturbance injected, a protection operating, or a scenario's event: announced, never written
    to CIM."""

    recordable: ClassVar[bool] = True
    version: Literal["v1"] = "v1"
    timestamp: datetime = Field(description="When it happened, wall clock.")
    mRID: str = Field(description="The CIM object it happened to.", example="3f5e0000-0000-4000-8000-000000000021")
    kind: Literal[
        "open", "close", "trip", "reconnect", "short_circuit", "clear_short_circuit", "load_step", "reset"
    ] = Field(
        description="What happened.",
        example="trip",
    )
    cause: Literal["command", "disturbance", "protection", "scenario"] = Field(
        description="Why: a command, a disturbance commanded, protection, or the scenario the simulation runs.",
        example="protection",
    )
    sim_time: float = Field(description="When, on the simulation's clock, s.", example=128.34)
    detail: str | None = Field(
        default=None,
        description="One line for a person, e.g. 'overload 1.3 x limit'.",
        example="fault cleared in 100 ms",
    )
    request_id: str | None = Field(
        default=None,
        description="The command it answers, if any.",
        example="5d0c8a3f1e2b4c6d9a7e0f1b2c3d4e5f",
    )
