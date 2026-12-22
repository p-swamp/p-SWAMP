"""The measurement window: the last ``seconds`` of every column of a feed's frames.

One per feed (``live.GridFeed``: the live grid's, and each replay's), written by its follower and
read by the panels, all on the event loop: nothing here needs a lock. A frame with a new layout (the
simulation rebuilt its model, or another recording) starts the window over, and so does ``clear``
(a replay that went back); either moves ``generation``, which is how a reader knows that what it has
of the window is void. Whether the columns are other ones too, the header's ``header_id`` says.
"""

from __future__ import annotations

import numpy as np

from pswamp_models.pmu import PmuFrame, PmuHeader
from pswamp_web.wire import Channel, channel_key

#: Short names for the measurements the live simulation carries, for a channel's label.
MEASUREMENT_LABELS = {
    "f": "Frequency",
    "df": "ROCOF",
    "V_Magnitude": "V mag",
    "V_Angle": "V angle",
    "I_Magnitude": "I mag",
    "I_Angle": "I angle",
}


def describe(header: PmuHeader) -> list[Channel]:
    """Every column of ``header``, as the channel picker lists it: a current's label names its branch."""
    channels = []
    for idx, (station, channel, measurement) in enumerate(zip(header.station, header.channel, header.measurement, strict=True)):
        what = MEASUREMENT_LABELS.get(measurement, measurement)
        if channel not in ("V", "f"):
            what = f"{channel} {what.removeprefix('I ')}"
        channels.append(
            Channel(
                idx=idx, station=station, channel=channel, measurement=measurement, label=f"{station} {what}",
                key=channel_key(station, channel, measurement),
            )
        )
    return channels


class MeasurementWindow:
    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self.header: PmuHeader | None = None
        #: Moves whenever the window starts over: with a new layout, or after ``clear``.
        self.generation = 0
        #: How many frames were appended in this generation, which is how a reader knows how many are new.
        self.appended = 0
        self.channels: list[Channel] = []
        self._t = np.full(0, np.nan)
        self._data = np.full((0, 0), np.nan)
        self._k = 0

    @property
    def n_samples(self) -> int:
        return len(self._t)

    def append(self, frame: PmuFrame) -> None:
        if self.header is None or frame.header.header_id != self.header.header_id:
            self._start(frame.header)
        self.header = frame.header  # the same layout, with what enrichment has added to it since
        self._put(frame.timestamp.timestamp(), np.array(frame.values, dtype=float))  # None is NaN

    def _put(self, t: float, values: np.ndarray) -> None:
        self._t[self._k] = t
        self._data[self._k] = values
        self._k = (self._k + 1) % len(self._t)
        self.appended += 1

    def backfill(self, frames: list[PmuFrame]) -> bool:
        """Put ``frames`` before what the window holds: the seconds before where a replay started,
        read after its first frames arrived. Only those of the window's layout and older than its
        oldest row are taken, the newest last; the window then starts a new generation (a reader is
        sent it whole) holding them and what it held. False, and the window untouched, for none."""
        if self.header is None or not self.appended:
            return False
        times, rows = self.snapshot(list(range(self.header.n_columns)))
        layout = self.header.header_id
        before = [frame for frame in frames if frame.header.header_id == layout and frame.timestamp.timestamp() < times[0]]
        if not before:
            return False
        header = self.header
        self._start(header)
        for frame in before[-len(self._t):]:
            self._put(frame.timestamp.timestamp(), np.array(frame.values, dtype=float))
        for t, values in zip(times, rows, strict=True):
            self._put(float(t), values)
        return True

    def clear(self) -> None:
        """Start over: forget the layout, so the next frame starts a new generation even in the same
        one (a replay that went back). Until then there is no header, which every reader checks."""
        self.header = None
        self.channels = []
        self.appended = 0

    def _start(self, header: PmuHeader) -> None:
        n = max(int(round(self.seconds * header.data_rate)), 1)
        self.header = header
        self.channels = describe(header)
        self._t = np.full(n, np.nan)
        self._data = np.full((n, header.n_columns), np.nan)
        self._k = 0
        self.appended = 0
        self.generation += 1

    def columns(self, measurement: str) -> list[int]:
        return [] if self.header is None else self.header.columns(measurement=measurement)

    def snapshot(self, columns: list[int]) -> tuple[np.ndarray, np.ndarray]:
        """The window's times and ``columns``, oldest first: only the rows appended so far, so a
        window still filling (a new layout, a replay just started) has no rows without a time. A
        chart takes its time axis from the first and last times, and a NaN there draws nothing."""
        n = len(self._t)
        filled = min(self.appended, n)
        order = (self._k - filled + np.arange(filled)) % max(n, 1)
        return self._t[order], self._data[np.ix_(order, columns)]

    def recent(self, columns: list[int], seconds: float) -> np.ndarray:
        """The last ``seconds`` of ``columns`` (fewer rows while the window fills)."""
        n = min(max(int(round(seconds * self.header.data_rate)), 1), self.appended, len(self._t)) if self.header else 0
        rows = (self._k - 1 - np.arange(n)) % max(len(self._t), 1)
        return self._data[np.ix_(rows, columns)]

    def latest(self, columns: list[int]) -> tuple[float, np.ndarray]:
        """The newest frame's time and ``columns``; NaN before the first."""
        if not self.appended:
            return float("nan"), np.full(len(columns), np.nan)
        row = (self._k - 1) % len(self._t)
        return float(self._t[row]), self._data[row, columns]
