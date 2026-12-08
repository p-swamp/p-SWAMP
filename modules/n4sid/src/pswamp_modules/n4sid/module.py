"""The N4SID mode estimation module: ``PmuFrame`` in, ``ModeEstimationResult`` out, ``eval_freq`` times a
second.

The desktop package's ``N4SIDApp`` (``pswamp.monitoring.n4sid``) as a module, with the estimation of
the oscillation monitoring experiments (``modeaveraging.n4sid``): missing data is tolerated, and
each mode comes with its amplitude and forcing. Every frame's frequency columns (measurement ``f``)
are appended to a window of the last ``window_s`` seconds. Every ``1 / eval_freq`` seconds of
*message* time, never wall-clock time, so a replay behaves as the live feed it recorded, the window
is put on a uniform time grid with short gaps interpolated (``core.fill_gaps``), and N4SID identifies
a state-space model of order ``sys_order`` from it (``core.n4sid``). Its eigenvalues are published,
each with its frequency, damping ratio, amplitude, forcing and observability mode shape.

A channel with too much missing data (a gap longer than ``max_gap`` seconds, or more than
``max_missing_frac`` of the window) is left out of that identification, and gets no mode shape. A
zero frequency (a PMU with no lock) counts as missing. Nothing is published until the window has
filled, nor while fewer than ``min_channels`` channels are usable.

A window with more usable channels than it can identify on (``core.max_signals``: 49 for 20 s at
50 Hz with 10 block rows) is identified on its first principal components instead, as many as fit
(``n_components="auto"``, the default), so a grid with many PMUs needs no tuning: the cost and the
shortest window then depend on the components, not on the number of channels, and the mode shapes
are still per channel. A number fixes the components; ``None`` never uses them, and a window with
too many channels is then an error.

Each evaluation sets the module's ``status`` from the electromechanical modes (0.1-2 Hz), as the
desktop application does: ``Emergency`` when one is damped below 3 %, ``Alert`` below 7 %, ``OK``
otherwise. It raises no alarm: one window's damping is too noisy, and a window that spans a step in
the grid gives modes that are no modes at all (damping far below zero). The alarms are the mode
bank's (``mode-bank``), which clusters these estimates over minutes and follows each mode's
excitation.

The defaults are those the mode bank is tuned for: a 20 s window, a new one every second.

An evaluation takes a while (about 0.13 s for 45 channels over 20 s at 50 Hz, with one
BLAS thread, as the image has), so the module is ``blocking``: hosted, it runs in a thread, off the
host's event loop, and its input queue holds the frames that arrive meanwhile.

``process`` is plain synchronous code returning the body; the base class wraps it in
``ModeEstimationResult``. The same module runs hosted, or from a script::

    for frame in frames:
        for message in module.run(frame):
            message.result.modes   # [ModeEstimate(frequency_hz=..., damping=..., ...), ...]

The window is the module's state: ``reset`` drops it when the stream starts over (a seek, a loop),
and a frame with a new channel layout replaces it.
"""

import math

import numpy as np

from pswamp_core.modules import Module
from pswamp_models.common import AppStatus
from pswamp_models.n4sid import ModeChannel, ModeEstimate, ModeEstimationBody, ModeEstimationResult
from pswamp_models.pmu import PmuFrame
from pswamp_modules.n4sid.core import fill_gaps, n4sid

__all__ = ["N4SIDModule"]

WINDOW_S = 20.0  # seconds of history each identification uses (what the mode bank is tuned for)
EVAL_FREQ = 1.0  # identifications per second of message time
SYS_ORDER = 10  # order of the identified state-space model
NUM_BLOCK_ROWS = 10  # block rows of the Hankel matrices
MAX_GAP = 0.1  # seconds: the longest gap in a channel that is interpolated
MAX_MISSING_FRAC = 0.05  # the largest fraction of a channel's window that may be missing
MIN_CHANNELS = 2  # the fewest usable channels an identification is run with
N_COMPONENTS = "auto"  # principal components to identify on: "auto" (only if the channels do not fit), a number, or None (never)
EMERGENCY_DAMPING = 0.03  # damping ratio below which an electromechanical mode is an emergency
ALERT_DAMPING = 0.07  # ... and an alert


def _finite(value: float) -> float | None:
    """A float for the wire: ``None`` for NaN or infinity, which JSON cannot carry."""
    value = float(value)
    return value if math.isfinite(value) else None


def status_of(damping: np.ndarray, em_idx: np.ndarray) -> AppStatus:
    """The desktop ``N4SIDApp``'s status: from the least damped electromechanical mode."""
    em = damping[em_idx]
    if np.any(em < EMERGENCY_DAMPING):
        return "Emergency"
    if np.any(em < ALERT_DAMPING):
        return "Alert"
    return "OK"


class N4SIDModule(Module):
    name = "n4sid"
    inputs = (PmuFrame,)
    outputs = (ModeEstimationResult,)
    blocking = True
    #: 10 s of frames at 50 Hz may queue while an evaluation runs (the default is 64): a dropped
    #: frame is a gap in the window, which costs channels once it is longer than ``max_gap``.
    maxsize = 500

    def __init__(
        self,
        window_s=WINDOW_S,
        eval_freq=EVAL_FREQ,
        sys_order=SYS_ORDER,
        num_block_rows=NUM_BLOCK_ROWS,
        max_gap=MAX_GAP,
        max_missing_frac=MAX_MISSING_FRAC,
        min_channels=MIN_CHANNELS,
        n_components=N_COMPONENTS,
    ):
        super().__init__()
        self.window_s = window_s
        self.eval_freq = eval_freq
        self.sys_order = sys_order
        self.num_block_rows = num_block_rows
        self.max_gap = max_gap
        self.max_missing_frac = max_missing_frac
        self.min_channels = min_channels
        self.n_components = n_components
        self.parameters = {
            "window_s": window_s,
            "eval_freq": eval_freq,
            "sys_order": sys_order,
            "num_block_rows": num_block_rows,
            "max_gap": max_gap,
            "max_missing_frac": max_missing_frac,
            "min_channels": min_channels,
            "n_components": n_components,
        }
        self.reset()

    def reset(self) -> None:
        self._header_id: str | None = None
        self._columns: list[int] = []
        self._channels: list[ModeChannel] = []
        self._next_eval: float | None = None
        self.status: AppStatus = "OK"

    def _new_window(self, frame: PmuFrame) -> None:
        """A window sized for this frame's layout and rate."""
        header = frame.header
        self._header_id = header.header_id
        self._columns = header.columns(measurement="f")
        self._channels = [
            ModeChannel(
                station=header.station[i],
                channel=header.channel[i],
                analog=header.analog[i] if header.analog else None,
                used=False,
            )
            for i in self._columns
        ]
        self._dt = 1.0 / header.data_rate
        n_samples = max(int(round(self.window_s * header.data_rate)), 1)
        self._time = np.full(n_samples, np.nan)
        self._data = np.full((n_samples, len(self._columns)), np.nan)
        self._k = 0  # the row to be overwritten next
        self._next_eval = None

    def process(self, frame: PmuFrame) -> ModeEstimationBody | None:
        if frame.header.header_id != self._header_id:
            self._new_window(frame)
        if not self._columns:
            return None  # no frequency channels in this stream

        t = frame.timestamp.timestamp()
        values = np.array([frame.values[i] for i in self._columns], dtype=float)
        values[values == 0] = np.nan
        self._time[self._k] = t
        self._data[self._k] = values
        self._k = (self._k + 1) % len(self._time)

        if self._next_eval is not None and t < self._next_eval:
            return None
        if np.isnan(self._time).any():
            return None  # the window has not filled yet
        self._next_eval = t + 1 / self.eval_freq

        order = np.roll(np.arange(len(self._time)), -self._k)  # oldest first
        y = fill_gaps(self._time[order], self._data[order], self._dt, self.max_gap, self.max_missing_frac)
        used = ~np.any(np.isnan(y), axis=0)
        if used.sum() < self.min_channels:
            return None

        sid = n4sid(
            y, self._dt, sys_order=self.sys_order, num_block_rows=self.num_block_rows, n_components=self.n_components
        )
        self.status = status_of(sid["damping"], sid["em_idx"])
        shapes = sid["mode_shapes"]
        modes = [
            ModeEstimate(
                frequency_hz=_finite(sid["freq"][j]),
                damping=_finite(sid["damping"][j]),
                eigenvalue_real=_finite(sid["eigs"][j].real),
                eigenvalue_imag=_finite(sid["eigs"][j].imag),
                electromechanical=bool(sid["em_idx"][j]),
                amplitude=_finite(sid["amplitude"][j]),
                forcing=_finite(sid["forcing"][j]),
                shape_magnitude=[_finite(v) for v in np.abs(shapes[:, j])],
                shape_angle_deg=[_finite(v) for v in np.degrees(np.angle(shapes[:, j]))],
            )
            for j in range(shapes.shape[1])
        ]
        body = ModeEstimationBody(
            header_id=self._header_id,
            channels=[c.model_copy(update={"used": bool(u)}) for c, u in zip(self._channels, used)],
            modes=modes,
            status=self.status,
        )
        return body
