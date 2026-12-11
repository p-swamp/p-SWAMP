# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""``ScadaScan``: one SCADA scan, every value read at the same instant."""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import BaseModel

from ..common import Field
from ..common.data_model import DataModel

__all__ = ["AnalogReading", "DiscreteReading", "ScadaScan"]


class AnalogReading(BaseModel):
    """The value of one ``Analog``, in the units it declares (``unitMultiplier`` and ``unitSymbol``:
    MW, Mvar, kV, A), its sign as CGMES has it (``positiveFlowIn``: a power flowing into the equipment
    at its terminal is positive, so a generator's is negative)."""

    mRID: str = Field(description="The Analog's mRID.")
    value: float = Field(allow_inf_nan=False, description="The value, in the Analog's own unit and sign.")


class DiscreteReading(BaseModel):
    """The value of one ``Discrete``: for a ``SwitchPosition``, 1 closed and 0 open."""

    mRID: str = Field(description="The Discrete's mRID.")
    value: int = Field(description="The state; for a SwitchPosition, 1 closed and 0 open.")


class ScadaScan(DataModel):
    """One scan: every SCADA measurement that has a value, read at one instant. A measurement left
    out has no value now (the part of the grid it is on is not simulated, say)."""

    recordable: ClassVar[bool] = True
    version: Literal["v1"] = "v1"
    source: str = Field(
        description="Who scanned: a SCADA feed, or the live simulation ('rtsim-from-cim').",
        example="rtsim-from-cim",
    )
    sim_time: float | None = Field(
        default=None,
        description="When, on a simulation's clock, s; null from a real feed.",
        example=130.0,
    )
    cimReferenceId: str | None = Field(
        default=None,
        description="The grid the measurements are of: its EQ model's id.",
        example="3f5e0000-0000-4000-8000-000000000001",
    )
    analogs: list[AnalogReading] = Field(
        default_factory=list,
        description="Each Analog's value (P, Q, V...).",
        example=[
            {"mRID": "3f5e0000-0000-4000-8000-000000000201", "value": 412.6},
            {"mRID": "3f5e0000-0000-4000-8000-000000000202", "value": -36.1},
            {"mRID": "3f5e0000-0000-4000-8000-000000000203", "value": -500.0},
        ],
    )
    discretes: list[DiscreteReading] = Field(
        default_factory=list,
        description="Each Discrete's value (switch positions).",
        example=[
            {"mRID": "3f5e0000-0000-4000-8000-000000000301", "value": 1},
            {"mRID": "3f5e0000-0000-4000-8000-000000000302", "value": 0},
        ],
    )
