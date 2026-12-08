# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""``PmuFrame``: one instant of every channel in a stream, with its layout.

This is the shape p-SWAMP's applications consume (a labelled row per instant,
over a station / channel / measurement header) as a wire model.

**Every frame carries its layout** (``PmuFrame.header``). That repeats the
header at the frame rate (about 1.2x the bytes once a broker compresses a
batch), and in return any single frame is enough to work from: a module reads
the layout off the frame in hand, a late subscriber needs nothing else, and a
changed layout is just the next frame's header. ``header_id`` is a content
hash, so a consumer can tell cheaply whether the layout changed.

``values`` is ``float | None`` because NaN is not JSON: pydantic writes NaN as
``null``, and the type says so in the browser's contract.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from functools import cached_property
from typing import ClassVar, Literal

from pydantic import BaseModel, computed_field, model_validator

from ..common import Field
from ..common.data_model import DataModel

__all__ = ["PmuFrame", "PmuHeader", "header_id_of"]


def header_id_of(
    station: list[str], channel: list[str], measurement: list[str], units: list[str], data_rate: float
) -> str:
    """A short content hash of a layout."""
    digest = hashlib.sha1()
    for row in (station, channel, measurement, units):
        digest.update("\x1f".join(row).encode())
        digest.update(b"\x1e")
    digest.update(repr(float(data_rate)).encode())
    return digest.hexdigest()[:12]


class PmuHeader(BaseModel):
    """The channel layout of a stream: one entry per column of a frame.

    The label rows are the ones p-SWAMP's ``Indexer`` queries, so
    ``columns(measurement="f")`` selects inputs the same way here.
    """

    station: list[str] = Field(
        description="Per column: the station (PMU) the value is from.",
        example=[
            "Alpha_400",
            "Alpha_400",
            "Alpha_400",
            "Alpha_400",
            "Beta_400",
            "Beta_400",
            "Beta_400",
            "Beta_400",
            "Alpha_400",
            "Alpha_400",
        ],
    )
    channel: list[str] = Field(
        description="Per column: the phasor or signal name.",
        example=["V", "V", "f", "f", "V", "V", "f", "f", "I_Alpha-Beta_400_kV_line", "I_Alpha-Beta_400_kV_line"],
    )
    measurement: list[str] = Field(
        description='Per column: "f", "df", "<name>_Magnitude" or "<name>_Angle".',
        example=["V_Magnitude", "V_Angle", "f", "df", "V_Magnitude", "V_Angle", "f", "df", "I_Magnitude", "I_Angle"],
    )
    units: list[str] = Field(
        description="Per column: the unit of the value.",
        example=["kV", "deg", "Hz", "Hz/s", "kV", "deg", "Hz", "Hz/s", "A", "deg"],
    )
    data_rate: float = Field(gt=0, description="Frames per second.", example=50.0)
    cimReferenceId: str | None = Field(
        default=None,
        description="The grid (CIM) data that applies to this layout. Set by the pipeline's enrichment, never by a source.",
        example="3f5e0000-0000-4000-8000-000000000001",
    )
    analog: list[str | None] | None = Field(
        default=None,
        description=(
            "Per column: the mRID of the CIM Analog it measures, in the grid `cimReferenceId` names; "
            "null where the column has none. The two columns of a phasor share one Analog."
        ),
        example=[
            "3f5e0000-0000-4000-8000-000000000101",
            "3f5e0000-0000-4000-8000-000000000101",
            "3f5e0000-0000-4000-8000-000000000102",
            "3f5e0000-0000-4000-8000-000000000103",
            "3f5e0000-0000-4000-8000-000000000111",
            "3f5e0000-0000-4000-8000-000000000111",
            "3f5e0000-0000-4000-8000-000000000112",
            "3f5e0000-0000-4000-8000-000000000113",
            "3f5e0000-0000-4000-8000-000000000121",
            "3f5e0000-0000-4000-8000-000000000121",
        ],
    )

    @model_validator(mode="after")
    def _rows_align(self) -> PmuHeader:
        if len({len(self.station), len(self.channel), len(self.measurement), len(self.units)}) != 1:
            raise ValueError("station, channel, measurement and units must be the same length")
        if self.analog is not None and len(self.analog) != len(self.station):
            raise ValueError("analog must have one entry per column")
        return self

    # Excludes cimReferenceId and analog: the layout is the same with or without them.
    @computed_field(description="Content hash of the layout; equal layouts share it.")  # type: ignore[prop-decorator]
    @cached_property
    def header_id(self) -> str:
        return header_id_of(self.station, self.channel, self.measurement, self.units, self.data_rate)

    @property
    def n_columns(self) -> int:
        return len(self.station)

    @property
    def stations(self) -> list[str]:
        """The distinct stations, in column order."""
        return list(dict.fromkeys(self.station))

    def columns(
        self, *, station: str | None = None, channel: str | None = None, measurement: str | None = None
    ) -> list[int]:
        """The indexes of the columns matching every given label."""
        return [
            i
            for i in range(self.n_columns)
            if (station is None or self.station[i] == station)
            and (channel is None or self.channel[i] == channel)
            and (measurement is None or self.measurement[i] == measurement)
        ]


class PmuFrame(DataModel):
    """One instant of every channel in a stream."""

    recordable: ClassVar[bool] = True
    version: Literal["v1"] = "v1"
    timestamp: datetime = Field(description="The PMU time of this instant.", example="2026-03-14T09:26:53.020000Z")
    mRID: str = Field(description="The stream (a PDC, a recording).", example="live.rtsim")
    header: PmuHeader = Field(description="The channel layout; `values` follows its column order.")
    values: list[float | None] = Field(
        description="One value per header column; null where NaN.",
        example=[401.7, -3.42, 49.998, -0.002, 403.1, 0.0, 49.999, -0.001, 812.4, -31.6],
    )

    @model_validator(mode="after")
    def _width_matches_header(self) -> PmuFrame:
        if len(self.values) != self.header.n_columns:
            raise ValueError(f"{len(self.values)} values for {self.header.n_columns} header columns")
        return self
