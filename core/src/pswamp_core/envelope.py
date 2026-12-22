"""A window of some columns of the frames, thinned to what a chart can show: ``Envelope``, and ``thin``.

Every history source answers ``read_envelope(start, end, columns, points)`` (``SourceModule``): a
store that can thin as it reads (the recorder's DuckDB, a ClickHouse behind the remote data
contract) does it there; any other is thinned here, by ``thin`` over its ``read``. One answer, one
shape, whatever holds the frames, so a past window is read alike from either.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

from pswamp_models.pmu import PmuFrame

__all__ = ["Column", "Envelope", "thin"]

#: A column of the frames, by its labels: ``(station, channel, measurement)``. Its index is no use
#: across a window, since a new layout (the simulation rebuilt its model) moves it.
Column = tuple[str, str, str]


@dataclass(frozen=True)
class Envelope:
    """Some columns of the frames over a window, thinned to at most a number of points.

    Column-major: ``low[i]`` and ``high[i]`` are column ``i``'s, parallel to ``times``. At full rate
    (``bucket`` is ``None``) there is one point per frame and ``low`` *is* ``high``; thinned, one point
    per bucket of ``bucket`` seconds that holds a frame, at the bucket's start, with the least and the
    greatest value in it. ``None`` where a column has no value (not in that layout, NaN, or missing)."""

    #: Epoch seconds: a frame's timestamp, or a bucket's start.
    times: list[float]
    low: list[list[float | None]]
    high: list[list[float | None]]
    #: Seconds per bucket; ``None``: every frame.
    bucket: float | None
    #: Per column: whether any layout of the window has it.
    found: list[bool]


def _us(instant: datetime) -> int:
    return round(instant.timestamp() * 1e6)


def _value(values: Sequence[float | None], position: int | None) -> float | None:
    if position is None or position >= len(values):
        return None
    value = values[position]
    return None if value is None or math.isnan(value) else value


def thin(frames: Iterable[PmuFrame], start: datetime, end: datetime, columns: Sequence[Column], points: int) -> Envelope:
    """``columns`` of ``frames`` with ``start <= timestamp < end``, as an ``Envelope``: every frame when
    there are no more than ``points`` of them, otherwise the least and greatest value of each of
    ``points`` equal buckets from ``start``. Streams: it holds at most ``points`` frames' values and
    ``points`` buckets, whatever the window. ``frames`` need not be in order.

    Raises:
        ValueError: ``points`` below 1, or ``end`` not after ``start``.
    """
    if points < 1:
        raise ValueError("points must be at least 1")
    if end <= start:
        raise ValueError("end must be after start")
    n = len(columns)
    origin, stop = _us(start), _us(end)
    bucket_us = -(-(stop - origin) // points)  # rounded up: never more than ``points`` buckets
    found = [False] * n
    where: dict[str, list[int | None]] = {}
    rows: list[tuple[int, list[float | None]]] | None = []
    buckets: dict[int, list[float | None]] = {}
    for frame in frames:
        t = _us(frame.timestamp)
        if not origin <= t < stop:
            continue
        header = frame.header
        positions = where.get(header.header_id)
        if positions is None:
            index = {key: i for i, key in enumerate(zip(header.station, header.channel, header.measurement))}
            positions = where[header.header_id] = [index.get(tuple(column)) for column in columns]
            found = [was or p is not None for was, p in zip(found, positions)]
        values = [_value(frame.values, p) for p in positions]
        if rows is not None:
            rows.append((t, values))
            if len(rows) > points:
                rows = None  # more frames than points: the buckets are the answer
        extremes = buckets.setdefault((t - origin) // bucket_us, [None] * (2 * n))
        for k, value in enumerate(values):
            if value is None:
                continue
            low, high = extremes[2 * k], extremes[2 * k + 1]
            if low is None or value < low:
                extremes[2 * k] = value
            if high is None or value > high:
                extremes[2 * k + 1] = value
    if rows is not None:
        rows.sort(key=lambda row: row[0])
        values_by_column = [[row[1][i] for row in rows] for i in range(n)]
        return Envelope([t / 1e6 for t, _ in rows], values_by_column, values_by_column, None, found)
    ordered = sorted(buckets.items())
    times = [(origin + bucket * bucket_us) / 1e6 for bucket, _ in ordered]
    low = [[extremes[2 * i] for _, extremes in ordered] for i in range(n)]
    high = [[extremes[2 * i + 1] for _, extremes in ordered] for i in range(n)]
    return Envelope(times, low, high, bucket_us / 1e6, found)
