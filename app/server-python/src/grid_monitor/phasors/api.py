"""Voltage phasors, one per station of the live grid, each in the colour of its island.

The web counterpart of the desktop's ``visualization.voltage_phasor_plot``. Reads the newest frame
of the measurement window the time window plots, so it adds no store of its own, and sends it as a
snapshot: a dial reads the same at 5 Hz as at 10, and every message is every station.

The simulation measures a voltage in kV and an angle in degrees; the wire carries volts and radians,
as the dial has always been sent them.
"""

from datetime import datetime

from fastapi import APIRouter, WebSocket

import numpy as np

from pswamp_models.pmu import PmuHeader
from pswamp_web.pump import serve_ticks
from pswamp_web.wire import Phasor, PhasorSnapshot, sample

from ..folds import island_of
from ..live import LIVE, accept
from ..past import AT, NotRecorded, frame_at, islanding_at, read_at

PUSH_HZ = 5
#: A unit to volts, and to radians.
VOLTS = {"V": 1.0, "kV": 1e3}
RADIANS = {"rad": 1.0, "deg": np.pi / 180}

router = APIRouter()

def voltage_columns(header: PmuHeader) -> list[tuple[str, str, int, int, float, float]]:
    """(station, channel, magnitude column, angle column, to volts, to radians), per station."""
    angles = {(header.station[i], header.channel[i]): i for i in header.columns(measurement="V_Angle")}
    return [
        (header.station[i], header.channel[i], i, angles[key],
         VOLTS.get(header.units[i], 1.0), RADIANS.get(header.units[angles[key]], 1.0))
        for i in header.columns(measurement="V_Magnitude")
        if (key := (header.station[i], header.channel[i])) in angles
    ]  # fmt: skip


def snapshot(
    columns: list[tuple[str, str, int, int, float, float]], t: float, latest: np.ndarray, island_of: dict[str, int]
) -> PhasorSnapshot:
    """The dial's message from one frame: ``latest`` holds each station's magnitude and angle, in
    ``columns``' order, as the stream measures them. Live reads it from the window; a past time from
    the recording (``grid_monitor.past``)."""
    magnitudes = latest[0::2] * np.array([entry[4] for entry in columns])
    angles = latest[1::2] * np.array([entry[5] for entry in columns])

    finite = magnitudes[np.isfinite(magnitudes)]
    mag_ref = float(np.max(finite)) if finite.size else None
    # A circular mean: angles wrap at +/-pi, and a plain average lands in the wrong place there.
    finite_angles = angles[np.isfinite(angles)]
    ang_ref = (
        float(np.arctan2(np.mean(np.sin(finite_angles)), np.mean(np.cos(finite_angles)))) if finite_angles.size else None
    )
    return PhasorSnapshot(
        t=t if np.isfinite(t) else 0.0,
        phasors=[
            Phasor(
                station=station,
                channel=channel,
                mag=sample(magnitude, 1),  # volts to a tenth, radians to six decimals: finer than a dial shows
                ang=sample(angle, 6),
                island=island_of.get(station),
            )
            for (station, channel, *_), magnitude, angle in zip(columns, magnitudes, angles, strict=True)
        ],
        mag_ref=sample(mag_ref),
        ang_ref=sample(ang_ref),
    )


_pairs: tuple[int, list[tuple[str, str, int, int, float, float]]] = (0, [])


def _voltage_columns() -> list[tuple[str, str, int, int, float, float]]:
    """``voltage_columns`` of the window's header, read once per layout."""
    global _pairs
    window = LIVE.window
    if _pairs[0] != window.generation:
        _pairs = (window.generation, voltage_columns(window.header))
    return _pairs[1]


def snapshot_message() -> PhasorSnapshot | None:
    if LIVE.window.header is None:
        return None
    columns = _voltage_columns()
    t, latest = LIVE.window.latest([c for entry in columns for c in (entry[2], entry[3])])
    return snapshot(columns, t, latest, LIVE.island_of)


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    if await accept(ws):
        await serve_ticks(ws, PUSH_HZ, snapshot_message)


def phasors_at(at: datetime) -> PhasorSnapshot:
    """The dial at ``at``: the last frame recorded then, coloured by the islands assessed then (none
    when the results are not recorded)."""
    frame = frame_at(at)
    if frame is None:
        raise NotRecorded("no frame was recorded at that time")
    columns = voltage_columns(frame.header)
    values = np.array(frame.values, dtype=float)  # None is NaN
    latest = values[[c for entry in columns for c in (entry[2], entry[3])]]
    try:
        islanding = islanding_at(at)
    except NotRecorded:
        islanding = None
    return snapshot(columns, frame.timestamp.timestamp(), latest, island_of(islanding) if islanding else {})


@router.get("/past", operation_id="phasors_past")
async def past(at: datetime = AT) -> PhasorSnapshot:
    """Every station's voltage phasor at ``at``, from the recorded frames. 404 when the frames are not
    recorded (a recorder of frames is opt-in), or none was at that time."""
    return await read_at(at, phasors_at)
