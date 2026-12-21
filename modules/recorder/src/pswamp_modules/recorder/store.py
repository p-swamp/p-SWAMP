"""The recordings on disk: DuckDB files, one per segment, in one folder.

A connection is opened per call and closed again, so a reader never meets a
writer's open file, in this process or another.

What each segment holds (each table's first and last instant, the frames' layouts) is read once per
version of its file and kept (``_INDEX``), so a read opens only the segments its window overlaps:
opening a segment costs about as much as reading a few seconds of it, and a folder holds days of them.
"""

from __future__ import annotations

import heapq
import logging
import threading
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
from pswamp_models.common import DataModel
from pswamp_models.pmu import PmuFrame, PmuHeader

from . import codecs
from .codecs import Codec, Entry, FrameCodec, epoch_us

__all__ = ["Column", "Envelope", "Store"]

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

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Index:
    """What one version of a segment's file holds: each table's first and last ``ts``, and the frames' layouts by id."""

    bounds: dict[str, tuple[datetime, datetime]]
    layouts: dict[str, PmuHeader]


#: Each segment's index, by its path, with the stamp (``_stamp``) of the file it was read from. Shared by every
#: ``Store``, since a reader is often built per request: a closed segment never changes, so it is read once.
_INDEX: dict[Path, tuple[tuple[int, int], _Index]] = {}
_INDEX_LOCK = threading.Lock()


def _stamp(path: Path) -> tuple[int, int]:
    """What changes whenever a segment is written: its latest modification and its size, the write-ahead log's included."""
    return max(_mtime(path), _mtime(path.with_name(path.name + ".wal"))), _size(path)


def _overlaps(bounds: tuple[datetime, datetime] | None, start: datetime | None, end: datetime | None, open_ended: bool) -> bool:
    """Whether a table with ``bounds`` may hold a ``ts`` with ``start <= ts < end``; ``open_ended``: it may grow past its last."""
    if bounds is None:
        return False
    low, high = bounds
    return (end is None or low < codecs.naive(end).replace(tzinfo=UTC)) and (
        open_ended or start is None or high >= codecs.naive(start).replace(tzinfo=UTC)
    )

#: How often, at most, a store with an age limit looks for expired segments while it has nothing to write.
AGE_SWEEP_SECONDS = 60.0


def _size(path: Path) -> int:
    """A segment's bytes on disk, its write-ahead log included; 0 when it is gone."""
    total = 0
    for each in (path, path.with_name(path.name + ".wal")):
        try:
            total += each.stat().st_size
        except FileNotFoundError:
            pass
    return total


def _mtime(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:
        return 0


class Store:
    """Messages buffered by ``append``, written by ``flush`` through their class's codec, read back by ``read``."""

    def __init__(
        self,
        folder: Path,
        *,
        roll: timedelta = timedelta(hours=6),
        flush_every: timedelta = timedelta(seconds=1),
        max_bytes: int = 5 * 1024**3,
        max_age: timedelta | None = None,
        max_buffer: int = 100_000,
        codecs: Sequence[Codec] = (FrameCodec(),),
    ) -> None:
        self.folder = folder
        #: What may be appended, by message class.
        self.codecs: dict[type[DataModel], Codec] = {codec.model: codec for codec in codecs}
        self.roll = roll
        self.max_bytes = max_bytes
        #: How long a closed segment is kept after it was last written; ``None``: until the bytes run out.
        self.max_age = max_age
        self.flush_every = flush_every
        #: Frames kept in memory while the disk refuses them; past it the oldest are dropped.
        self.max_buffer = max_buffer
        self._failing = False
        #: Held by whatever touches the buffer or the open segment: the run's worker thread appends
        #: (``process``) while another flushes a quiet feed, and a reader flushes before it reads.
        self._lock = threading.RLock()
        self._buffer: list[Entry] = []
        self._segment: Path | None = None
        #: What the segment being written holds one of, per codec (its ``segment_key``), and its first instant.
        self._keys: dict[str, str] = {}
        self._start: datetime | None = None
        self._flushed = time.monotonic()
        #: When age last swept the folder (monotonic); ``None``: not yet in this process.
        self._aged: float | None = None

    def _codec(self, message: DataModel) -> Codec:
        try:
            return self.codecs[type(message)]
        except KeyError:
            raise TypeError(f"recorder {self.folder}: no codec for {type(message).__name__}") from None

    def append(self, message: DataModel) -> None:
        """Buffer ``message``; one whose segment key differs, or a segment as old as ``roll`` (by message
        time), starts a new segment."""
        codec = self._codec(message)
        arrived = datetime.now(UTC)
        key, moment = codec.segment_key(message), codec.time(message) or arrived
        with self._lock:
            if self._start is not None and (self._keys.get(codec.table, key) != key or moment - self._start >= self.roll):
                self.roll_over()
            if self._start is None:
                self._start = moment
            self._keys.setdefault(codec.table, key)
            self._buffer.append(Entry(message, moment, arrived))
            if len(self._buffer) > self.max_buffer:
                dropped = len(self._buffer) - self.max_buffer
                del self._buffer[:dropped]
                logger.error("recorder %s: the disk is not taking frames; dropped the %d oldest buffered", self.folder, dropped)
            if time.monotonic() - self._flushed >= self.flush_every.total_seconds():
                self.flush()

    def roll_over(self) -> None:
        """Write what is buffered; the next frame opens a new segment."""
        with self._lock:
            self.flush()
            if self._buffer:
                # The write failed: these belong to the segment that is closing, and must not open the next one.
                logger.error("recorder %s: dropped %d frames that could not be written", self.folder, len(self._buffer))
                self._buffer.clear()
            self._segment = self._start = None
            self._keys = {}

    def flush(self) -> None:
        """Write what is buffered. A write the disk refuses is logged and retried at the next flush."""
        with self._lock:
            self._flushed = time.monotonic()
            if not self._buffer:
                # A recorder of rare messages (alarms) may flush nothing for days: age is still swept.
                if self.max_age is not None and (self._aged is None or self._flushed - self._aged >= AGE_SWEEP_SECONDS):
                    self._sweep()
                return
            try:
                self._write()
            except (duckdb.Error, OSError):
                if not self._failing:
                    logger.exception("recorder %s: cannot write %d buffered frames; will retry", self.folder, len(self._buffer))
                self._failing = True
                return
            self._failing = False
            self._buffer.clear()
            self._sweep()

    def _write(self) -> None:
        if self._segment is None:
            self.folder.mkdir(parents=True, exist_ok=True)
            self._segment = self._free_segment(self._buffer[0].ts)
        groups: dict[Codec, list[Entry]] = {}
        for entry in self._buffer:
            groups.setdefault(self._codec(entry.message), []).append(entry)
        con = duckdb.connect(str(self._segment))
        try:
            for codec in groups:
                codec.ensure(con)
            con.execute("BEGIN")  # all or nothing, so a retry after a failure cannot write a message twice
            for codec, entries in groups.items():
                codec.write(con, entries)
            con.execute("COMMIT")  # plain SQL: test_tools_layering keeps the call syntax for the CIM graph's writer
        finally:
            con.close()

    def _free_segment(self, first: datetime) -> Path:
        """A segment is always a new file: a stream that starts again at the same instant must not append to the old one."""
        name = f"{codecs.naive(first):%Y%m%dT%H%M%S.%f}"
        path, n = self.folder / f"{name}.duckdb", 0
        while path.exists():
            n += 1
            path = self.folder / f"{name}_{n}.duckdb"  # '_' sorts after '.', so a name still orders by when it was made
        return path

    def _sweep(self) -> None:
        """Delete, oldest first (by when they were written), every segment last written more than ``max_age``
        ago, then more while the folder is over ``max_bytes``; never the open one."""
        segments = self.segments()
        total = sum(_size(path) for path in segments)
        if self.max_age is not None:
            self._aged = time.monotonic()
        expired = None if self.max_age is None else time.time_ns() - int(self.max_age.total_seconds() * 1e9)
        for path in sorted((p for p in segments if p != self._segment), key=lambda p: (_mtime(p), p.name)):
            if total <= self.max_bytes and (expired is None or _mtime(path) >= expired):
                return
            size = _size(path)
            try:
                path.unlink(missing_ok=True)
                path.with_name(path.name + ".wal").unlink(missing_ok=True)
            except OSError:  # a reader has it open (Windows): leave it for the next sweep
                continue
            total -= size

    def segments(self) -> list[Path]:
        return sorted(self.folder.glob("*.duckdb"))

    def _index(self, segment: Path) -> _Index | None:
        """What ``segment`` holds, from ``_INDEX`` while its file is unchanged; ``None`` when it is gone or unreadable."""
        stamp = _stamp(segment)
        with _INDEX_LOCK:
            held = _INDEX.get(segment)
        if held is not None and held[0] == stamp:
            return held[1]
        con = self._open(segment)
        if con is None:
            return None
        try:
            tables = {row[0] for row in con.execute("SHOW TABLES").fetchall()}
            bounds: dict[str, tuple[datetime, datetime]] = {}
            for table in sorted(t for t in tables if t == FrameCodec.table or t.startswith("t_")):
                low, high = con.execute(f'SELECT min(ts), max(ts) FROM "{table}"').fetchone()
                if low is not None:
                    bounds[table] = (low.replace(tzinfo=UTC), high.replace(tzinfo=UTC))
            layouts = FrameCodec().layouts(con) if "layouts" in tables else {}
        except duckdb.Error:  # the writer is making its tables: read it again next time
            logger.debug("recorder %s: cannot index segment %s yet", self.folder, segment.name, exc_info=True)
            return _Index({}, {})
        finally:
            con.close()
        index = _Index(bounds, layouts)
        with _INDEX_LOCK:
            _INDEX[segment] = (stamp, index)
        return index

    def _overlapping(
        self, start: datetime | None, end: datetime | None, tables: Sequence[str]
    ) -> Iterator[tuple[Path, _Index]]:
        """The segments, in the order of their names, that hold one of ``tables`` with a ``ts`` in ``[start, end)``,
        each with its index. The newest may still grow, so only its first instant is compared."""
        segments = self.segments()
        held = set(segments)
        with _INDEX_LOCK:  # forget the segments swept since
            for gone in [p for p in _INDEX if p.parent == self.folder and p not in held]:
                del _INDEX[gone]
        for n, segment in enumerate(segments):
            index = self._index(segment)
            if index is None:
                continue
            newest = n == len(segments) - 1
            if any(_overlaps(index.bounds.get(table), start, end, newest) for table in tables):
                yield segment, index

    def _open(self, segment: Path) -> duckdb.DuckDBPyConnection | None:
        """A connection to ``segment``, or ``None`` when it is gone (swept) or unreadable (logged, skipped)."""
        try:
            return duckdb.connect(str(segment))
        except (duckdb.Error, OSError):
            if segment.exists():
                logger.exception("recorder %s: cannot open segment %s", self.folder, segment.name)
            return None

    def read(self, start: datetime | None = None, end: datetime | None = None) -> Iterator[PmuFrame]:
        """The frames with ``start <= timestamp < end``, segment by segment (see the README on their order)."""
        self.flush()
        codec = self.codecs.get(PmuFrame)
        if codec is None:
            return
        for segment, _ in self._overlapping(start, end, [codec.table]):
            con = self._open(segment)
            if con is None:
                continue
            try:
                yield from codec.read(con, start, end)
            finally:
                con.close()

    def read_messages(
        self, start: datetime | None = None, end: datetime | None = None, topics: Sequence[str] | None = None
    ) -> Iterator[DataModel]:
        """The messages of ``topics`` (all the store holds when ``None``) with ``start <= ts < end``: segment by
        segment as ``read``, and inside a segment merged by ``ts``, so the topics interleave as they happened."""
        self.flush()
        chosen = [c for c in self.codecs.values() if topics is None or c.model.topic_name() in topics]
        unknown = set(topics or ()) - {c.model.topic_name() for c in self.codecs.values()}
        if unknown:
            raise ValueError(f"recorder {self.folder}: nothing is recorded as {sorted(unknown)}; has {sorted(c.model.topic_name() for c in self.codecs.values())}")
        for segment, _ in self._overlapping(start, end, [c.table for c in chosen]):
            con = self._open(segment)
            if con is None:
                continue
            try:
                for entry in heapq.merge(*(c.read_entries(con, start, end) for c in chosen), key=lambda e: e.ts):
                    yield entry.message
            finally:
                con.close()

    def read_envelope(self, start: datetime, end: datetime, columns: Sequence[Column], points: int) -> Envelope:
        """``columns`` of the frames with ``start <= timestamp < end``: every frame when the window holds
        no more than ``points`` of them at the fastest rate it was recorded at, otherwise the least and
        greatest value of each of ``points`` equal buckets, computed by DuckDB as it reads (see
        ``Envelope``). The reply is at most ``points`` long either way, whatever the window."""
        if points < 1:
            raise ValueError("points must be at least 1")
        if end <= start:
            raise ValueError("end must be after start")
        self.flush()
        codec = self.codecs.get(PmuFrame)
        found = [False] * len(columns)
        if not isinstance(codec, FrameCodec):
            return Envelope([], [[] for _ in columns], [[] for _ in columns], None, found)
        # The layouts of the segments the window overlaps: the fastest rate decides between every frame and buckets.
        plans: list[tuple[Path, str, list[int | None]]] = []
        rate = 0.0
        for segment, index in self._overlapping(start, end, [codec.table]):
            for layout, header in index.layouts.items():
                where = {key: i for i, key in enumerate(zip(header.station, header.channel, header.measurement))}
                positions = [where.get(tuple(column)) for column in columns]
                found = [was or p is not None for was, p in zip(found, positions)]
                plans.append((segment, layout, positions))
                rate = max(rate, header.data_rate)
        span_us = epoch_us(end) - epoch_us(start)
        thinned = rate > 0 and span_us * rate / 1e6 > points
        bucket_us = -(-span_us // points) if thinned else None  # rounded up: never more than ``points`` buckets
        rows: list[tuple] = []
        by_segment: dict[Path, list[tuple[str, list[int | None]]]] = {}
        for segment, layout, positions in plans:
            by_segment.setdefault(segment, []).append((layout, positions))
        for segment, layouts in by_segment.items():
            con = self._open(segment)
            if con is None:
                continue
            try:
                for layout, positions in layouts:
                    rows += codec.read_columns(con, layout, positions, start, end, bucket_us)
            except duckdb.CatalogException:  # made, and its table not yet
                continue
            finally:
                con.close()
        rows.sort(key=lambda row: row[0])
        n = len(columns)
        if bucket_us is None:
            times = [row[0] / 1e6 for row in rows]
            values = [[row[1 + i] for row in rows] for i in range(n)]
            return Envelope(times, values, values, None, found)
        # A bucket a segment boundary cuts is in two segments' rows: fold them.
        merged: dict[int, list[float | None]] = {}
        for bucket, *extremes in rows:
            held = merged.get(bucket)
            if held is None:
                merged[bucket] = list(extremes)
                continue
            for k, value in enumerate(extremes):
                if value is not None and (held[k] is None or (value < held[k] if k % 2 == 0 else value > held[k])):
                    held[k] = value
        origin = epoch_us(start)
        times = [(origin + bucket * bucket_us) / 1e6 for bucket in merged]
        low = [[extremes[2 * i] for extremes in merged.values()] for i in range(n)]
        high = [[extremes[2 * i + 1] for extremes in merged.values()] for i in range(n)]
        return Envelope(times, low, high, bucket_us / 1e6, found)

    def bounds(self) -> tuple[datetime, datetime] | None:
        """The first and last instants of frames held, or ``None``."""
        codec = self.codecs.get(PmuFrame)
        first = last = None
        for segment in self.segments() if codec else ():
            index = self._index(segment)
            found = None if index is None else index.bounds.get(codec.table)
            if found is not None:
                low, high = found
                first = low if first is None else min(first, low)
                last = high if last is None else max(last, high)
        return None if first is None else (first, last)
