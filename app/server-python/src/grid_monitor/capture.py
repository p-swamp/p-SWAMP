"""Alarm captures: the measurements around each alarm, from before it was raised until after it cleared.

The web counterpart of the desktop's alarm views (``gui/alarms/views/interactive.py``), which read
Kafka back from just before an alarm to keep every sample of it. Here the live grid's follower keeps
them itself: an alarm's ``init`` starts a capture, which takes what the measurement window still
holds from before the alarm (the window keeps 30 s), then every frame and every islanding assessment
until ``POST_ROLL_S`` after the alarm's ``not_critical``. So a capture is there whether anyone was
watching or not, and a browser that opens the alarm a minute later gets all of it.

**Why the lead is longer than the desktop's 5 s.** A detector raises its alarm when its window says
so: the islanding detector judges the last 10 s, so its alarm comes up to 10 s after the split. A
capture starts ``PRE_ROLL_S`` before the window of the module that raised the alarm, as that module
last reported it (``LEAD_DEFAULT_S`` until it has).

What is kept is per station of the stream: its frequency, and its voltage's magnitude and angle
(volts and radians, as the phasor dial is sent them), as float32. In memory only, like everything
here: a capture goes with its alarm from the alarm list, the newest ``MAX_CAPTURES`` are kept, and
one stops growing after ``MAX_SECONDS``. A new layout of the stream (the simulation rebuilt its
model) ends a capture: its columns are no longer the same columns.

Everything here runs on the event loop, called by ``LiveGrid``.
"""

from __future__ import annotations

import bisect
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from pswamp_models.pmu import PmuHeader
from pswamp_web.wire import AlarmCapture, AlarmCaptureInstant, IslandingResult, Phasor, sample, series

from .window import MeasurementWindow

#: Seconds kept before the window of the module that raised the alarm.
PRE_ROLL_S = 5.0
#: That window, until the module has reported it.
LEAD_DEFAULT_S = 10.0
#: Seconds kept after the alarm cleared (the desktop view's 10 s).
POST_ROLL_S = 10.0
#: A capture stops growing after this many seconds; it says it was cut short.
MAX_SECONDS = 15 * 60
#: Captures kept, newest first; an older alarm's goes.
MAX_CAPTURES = 20
#: The overview's points per trace at most: a capture longer than that is sent as the min and max
#: of each stretch, so a spike survives the thinning.
OVERVIEW_POINTS = 2000

#: A unit to volts, and to radians (as the phasors panel converts them).
VOLTS = {"V": 1.0, "kV": 1e3}
RADIANS = {"rad": 1.0, "deg": np.pi / 180}


@dataclass(frozen=True)
class _Columns:
    """Where a capture's values are in the stream: per station, its frequency, voltage magnitude and
    voltage angle (-1 where the stream has none), and what turns each into Hz, volts and radians."""

    stations: list[str]
    take: np.ndarray  # 3 * n column indices: every f, then every V magnitude, then every V angle
    missing: np.ndarray  # where ``take`` has no column of its own
    scale: np.ndarray  # 3 * n factors

    @classmethod
    def of(cls, header: PmuHeader) -> _Columns:
        f = header.columns(measurement="f")
        stations = list(dict.fromkeys(header.station[i] for i in f))
        first = lambda measurement: {  # noqa: E731
            station: i for i in reversed(header.columns(measurement=measurement)) if (station := header.station[i])
        }
        freq, mag, ang = first("f"), first("V_Magnitude"), first("V_Angle")
        take = [freq[s] for s in stations] + [mag.get(s, -1) for s in stations] + [ang.get(s, -1) for s in stations]
        scale = [1.0] * len(stations)
        scale += [VOLTS.get(header.units[i], 1.0) if i >= 0 else 1.0 for i in take[len(stations) : 2 * len(stations)]]
        scale += [RADIANS.get(header.units[i], 1.0) if i >= 0 else 1.0 for i in take[2 * len(stations) :]]
        columns = np.array(take, dtype=int)
        return cls(stations, np.maximum(columns, 0), columns < 0, np.array(scale, dtype=float))

    def rows(self, data: np.ndarray) -> np.ndarray:
        """The window's rows of every column (``take`` already applied), in Hz, volts and radians."""
        out = data * self.scale
        out[..., self.missing] = np.nan
        return out


class Capture:
    """One alarm's measurements: from ``lead_s + PRE_ROLL_S`` before it until ``POST_ROLL_S`` after it
    cleared. Started with the window as it is when the alarm arrives, then fed each frame."""

    def __init__(self, uuid: str, app_name: str, t_alarm: float, lead_s: float, window: MeasurementWindow) -> None:
        self.uuid = uuid
        self.app_name = app_name
        self.t_alarm_start = t_alarm
        self.t_alarm_end: float | None = None
        self.t_from = t_alarm - lead_s - PRE_ROLL_S
        #: Still taking frames: until ``POST_ROLL_S`` after the alarm cleared, a new layout, or the cap.
        self.capturing = window.header is not None
        self.truncated = False
        self.header_id = window.header.header_id if window.header else None
        self.sampling_rate = window.header.data_rate if window.header else 0.0
        self.columns = _Columns.of(window.header) if window.header else _Columns([], np.zeros(0, int), np.zeros(0, bool), np.zeros(0))
        width = len(self.columns.take)
        self._t = np.empty(1024)
        self._v = np.empty((1024, width), dtype=np.float32)
        self._n = 0
        self._results: list[IslandingResult] = []
        self._result_t: list[float] = []
        if self.capturing:
            times, data = window.snapshot(list(self.columns.take))
            keep = np.isfinite(times) & (times >= self.t_from)
            for t, row in zip(times[keep], self.columns.rows(data[keep]), strict=True):
                self._push(float(t), row)

    # --- taking ---------------------------------------------------------------

    def _push(self, t: float, row: np.ndarray) -> None:
        if self._n == len(self._t):
            self._t = np.resize(self._t, 2 * self._n)
            self._v = np.resize(self._v, (2 * self._n, self._v.shape[1]))
        self._t[self._n] = t
        self._v[self._n] = row
        self._n += 1

    def take_latest(self, window: MeasurementWindow) -> None:
        """The window's newest frame, while the capture lasts."""
        if not self.capturing:
            return
        if window.header is None or window.header.header_id != self.header_id:
            self.capturing = False  # another layout: these are no longer the same columns
            return
        t, row = window.latest(list(self.columns.take))
        if not np.isfinite(t):
            return
        if self.t_alarm_end is not None and t > self.t_alarm_end + POST_ROLL_S:
            self.capturing = False
            return
        if t - self.t_from > MAX_SECONDS:
            self.capturing, self.truncated = False, True
            return
        self._push(t, self.columns.rows(row))

    def take_result(self, result: IslandingResult) -> None:
        """An islanding assessment: the one in force when the capture started, then each new one."""
        self._results.append(result)
        self._result_t.append(result.t)

    def end(self, t: float) -> None:
        """The alarm cleared at ``t``: the capture goes on for ``POST_ROLL_S`` more."""
        self.t_alarm_end = t

    # --- reading --------------------------------------------------------------

    @property
    def n_samples(self) -> int:
        return self._n

    def overview(self) -> AlarmCapture:
        """Every station's frequency over the whole capture, thinned to ``OVERVIEW_POINTS`` per trace."""
        n, k = self._n, len(self.columns.stations)
        t, f = self._t[:n], self._v[:n, :k].astype(float)
        if n > OVERVIEW_POINTS:
            buckets = OVERVIEW_POINTS // 2
            starts = np.linspace(0, n, buckets + 1, dtype=int)[:-1]
            ends = np.append(starts[1:], n) - 1
            with np.errstate(invalid="ignore"):
                low, high = np.fmin.reduceat(f, starts, axis=0), np.fmax.reduceat(f, starts, axis=0)
            t = np.column_stack([t[starts], t[ends]]).ravel()
            f = np.stack([low, high], axis=1).reshape(2 * buckets, k)
        return AlarmCapture(
            uuid=self.uuid,
            app_name=self.app_name,
            stations=self.columns.stations,
            t_from=self.t_from,
            t_alarm_start=self.t_alarm_start,
            t_alarm_end=self.t_alarm_end,
            capturing=self.capturing,
            truncated=self.truncated,
            n_samples=n,
            sampling_rate=self.sampling_rate,
            t=series(t, ndigits=3),
            f=[series(f[:, i]) for i in range(k)],
        )

    def at(self, t: float | None) -> AlarmCaptureInstant | None:
        """The sample at or just before ``t`` (the newest without one): every station's phasor, and
        the islanding assessment in force then. ``None`` while the capture holds no sample."""
        n = self._n
        if n == 0:
            return None
        i = n - 1 if t is None else max(int(np.searchsorted(self._t[:n], t, side="right")) - 1, 0)
        k = len(self.columns.stations)
        row = self._v[i].astype(float)
        at = float(self._t[i])
        j = bisect.bisect_right(self._result_t, at) - 1
        islanding = self._results[j] if j >= 0 else None
        island_of = {station: island.index for island in islanding.islands for station in island.stations} if islanding else {}
        mags, angs = row[k : 2 * k], row[2 * k :]
        finite = mags[np.isfinite(mags)]
        finite_angles = angs[np.isfinite(angs)]
        return AlarmCaptureInstant(
            uuid=self.uuid,
            t=at,
            frequencies=series(row[:k]),
            phasors=[
                Phasor(station=station, channel="V", mag=sample(mag, 1), ang=sample(ang, 6), island=island_of.get(station))
                for station, mag, ang in zip(self.columns.stations, mags, angs, strict=True)
            ],
            mag_ref=sample(np.max(finite)) if finite.size else None,
            # A circular mean: angles wrap at +/-pi.
            ang_ref=sample(np.arctan2(np.mean(np.sin(finite_angles)), np.mean(np.cos(finite_angles))))
            if finite_angles.size
            else None,
            islanding=islanding,
        )


class AlarmCaptures:
    """The captures of the alarms in the list, newest last; at most ``MAX_CAPTURES``."""

    def __init__(self) -> None:
        self._captures: OrderedDict[str, Capture] = OrderedDict()

    def start(self, uuid: str, app_name: str, t_alarm: float, lead_s: float, window: MeasurementWindow) -> None:
        if uuid in self._captures:
            return
        self._captures[uuid] = Capture(uuid, app_name, t_alarm, lead_s, window)
        while len(self._captures) > MAX_CAPTURES:
            self._captures.popitem(last=False)

    def end(self, uuid: str, t: float) -> None:
        capture = self._captures.get(uuid)
        if capture is not None:
            capture.end(t)

    def take_latest(self, window: MeasurementWindow) -> None:
        for capture in self._captures.values():
            capture.take_latest(window)

    def take_result(self, result: IslandingResult) -> None:
        for capture in self._captures.values():
            if capture.capturing:
                capture.take_result(result)

    def keep(self, listed: Callable[[str], bool]) -> None:
        """Drop the captures of alarms no longer in the list."""
        for uuid in [uuid for uuid in self._captures if not listed(uuid)]:
            del self._captures[uuid]

    def get(self, uuid: str) -> Capture | None:
        return self._captures.get(uuid)

    def __len__(self) -> int:
        return len(self._captures)
