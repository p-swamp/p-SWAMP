"""``ModeEstimationResult``: the N4SID module's result, one per evaluation.

The envelope's ``timestamp`` is the end of the window the modes were identified from. A value that
cannot be computed (NaN or infinite: an amplitude when the Kalman filter is unstable, the mode shape
at a channel left out of the identification) is ``null``.
"""

from typing import Literal

from pydantic import BaseModel

from ..common import AppStatus, ResultEnvelope
from ..common import Field

__all__ = ["ModeChannel", "ModeEstimate", "ModeEstimationBody", "ModeEstimationResult"]


class ModeChannel(BaseModel):
    """One frequency column of the stream, in the order the mode shapes follow."""

    station: str = Field(description="The station (PMU) it is measured at.")
    channel: str = Field(description="Its channel, as the stream names it.")
    analog: str | None = Field(
        default=None,
        description="The CIM Analog it measures (the frame's PmuHeader.analog), when the stream says.",
    )
    used: bool = Field(
        description="Whether it was in the identification: false when too much of it was missing in the window."
    )


class ModeEstimate(BaseModel):
    """One eigenvalue of the identified model, with its mode shape."""

    frequency_hz: float | None = Field(description="Imag(eigenvalue) / 2 pi [Hz]; negative for the conjugate.")
    damping: float | None = Field(description="Damping ratio, -Re(eigenvalue) / |eigenvalue| (0.05 is 5 %).")
    eigenvalue_real: float | None = Field(description="Real part of the continuous-time eigenvalue [1/s].")
    eigenvalue_imag: float | None = Field(description="Imaginary part of the continuous-time eigenvalue [rad/s].")
    electromechanical: bool = Field(
        description="Whether |frequency| is in the electromechanical band (0.1-2 Hz): the modes the status is set from."
    )
    amplitude: float | None = Field(
        description="Oscillation amplitude at the end of the window, at the channel where the mode is largest "
        "[measurement units: Hz]. Null when the identified model's Kalman filter is unstable."
    )
    forcing: float | None = Field(
        description="Standard deviation of the mode's forcing, as a continuous-time intensity [Hz/sqrt(s)]."
    )
    shape_magnitude: list[float | None] = Field(
        description="Observability mode shape: magnitude per channel, in the order of `channels`; null where unused."
    )
    shape_angle_deg: list[float | None] = Field(
        description="Observability mode shape: angle per channel [deg], in the order of `channels`; null where unused."
    )


class ModeEstimationBody(BaseModel):
    header_id: str = Field(
        description="The layout the window was taken from (PmuHeader.header_id).",
        example="fa3f8ff01947",
    )
    channels: list[ModeChannel] = Field(
        description="The frequency columns of that layout, as the mode shapes follow.",
        example=[
            {"station": "Alpha_400", "channel": "f", "analog": "3f5e0000-0000-4000-8000-000000000102", "used": True},
            {"station": "Beta_400", "channel": "f", "analog": "3f5e0000-0000-4000-8000-000000000112", "used": True},
            {"station": "Gamma_400", "channel": "f", "analog": "3f5e0000-0000-4000-8000-000000000132", "used": True},
            {"station": "Gamma_132", "channel": "f", "analog": "3f5e0000-0000-4000-8000-000000000142", "used": True},
        ],
    )
    modes: list[ModeEstimate] = Field(
        description="Every eigenvalue of the identified model (conjugates included): the electromechanical ones "
        "first, least damped first, then the rest.",
        example=[
            {
                "frequency_hz": 0.62,
                "damping": 0.041,
                "eigenvalue_real": -0.16,
                "eigenvalue_imag": 3.896,
                "electromechanical": True,
                "amplitude": 0.0021,
                "forcing": 0.0008,
                "shape_magnitude": [1.0, 0.83, 0.41, 0.39],
                "shape_angle_deg": [0.0, -12.5, 171.2, 169.8],
            },
        ],
    )
    status: AppStatus = Field(
        description="'Emergency' if an electromechanical mode is damped below 3 %, 'Alert' below 7 %, else 'OK'.",
        example="Alert",
    )


class ModeEstimationResult(ResultEnvelope[ModeEstimationBody]):
    __example__ = {"app": {"name": "n4sid"}, "parameters": {"window_s": 60.0, "order": 8}}

    version: Literal["v1"] = "v1"
