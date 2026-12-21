"""The store's index of its segments: a read opens only the segments its window overlaps, and a
segment that is written again is indexed again."""

from datetime import UTC, datetime, timedelta

from pswamp_models.pmu import PmuFrame, PmuHeader
from pswamp_modules.recorder import Recorder
from pswamp_modules.recorder.store import Store

T0 = datetime(2026, 3, 14, 13, 5, tzinfo=UTC)
F = ("3000", "f", "f")
HEADER = PmuHeader(station=["3000"], channel=["f"], measurement=["f"], units=["Hz"], data_rate=50.0)


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def frame(seconds: float) -> PmuFrame:
    return PmuFrame(timestamp=at(seconds), mRID="test", header=HEADER, values=[50.0 + seconds / 1000])


def three_segments(tmp_path) -> Recorder:
    """Three segments of a second each, ten seconds apart."""
    writer = Recorder(dir=tmp_path)
    for start in (0, 10, 20):
        for k in range(50):
            writer.run(frame(start + k / 50))
        writer.reset()  # the stream starts over: a segment of its own
    return Recorder(dir=tmp_path)


def opened(monkeypatch) -> list[str]:
    """The names of the segments the store opens from now on."""
    names: list[str] = []
    real = Store._open

    def spy(self, segment):
        names.append(segment.name)
        return real(self, segment)

    monkeypatch.setattr(Store, "_open", spy)
    return names


def test_a_read_opens_only_the_segments_its_window_overlaps(tmp_path, monkeypatch):
    recorder = three_segments(tmp_path)
    segments = [path.name for path in recorder.store.segments()]
    assert len(segments) == 3
    recorder.store.bounds()  # indexes all three
    names = opened(monkeypatch)

    got = recorder.read_envelope(at(10), at(11), [F], points=100)
    assert len(got.times) == 50 and got.found == [True]
    assert names == [segments[1]]

    names.clear()
    assert [f.timestamp for f in recorder.read(at(20.5), at(30))] == [at(20 + k / 50) for k in range(25, 50)]
    assert names == [segments[2]]

    names.clear()
    assert recorder.read_envelope(at(5), at(9), [F], points=100).times == []
    assert names == []  # a gap between segments opens none


def test_a_new_reader_uses_the_index_and_a_written_segment_is_indexed_again(tmp_path, monkeypatch):
    recorder = three_segments(tmp_path)
    recorder.store.bounds()
    names = opened(monkeypatch)
    again = Recorder(dir=tmp_path)  # a reader built per request, as the server's are
    assert again.coverage() is not None
    assert names == []

    writer = Recorder(dir=tmp_path)
    for k in range(50):
        writer.run(frame(30 + k / 50))
    writer.flush()
    assert again.coverage().end > at(30.9)  # the new segment: read, and indexed
    assert len(again.read_envelope(at(30), at(31), [F], points=100).times) == 50


def test_the_newest_segment_is_read_past_its_indexed_end(tmp_path, monkeypatch):
    """The segment being written grows between a read's index and its query: a window past the last
    frame the index saw still asks it. (The index is held stale here, as a race would leave it.)"""
    writer = Recorder(dir=tmp_path)
    for k in range(50):
        writer.run(frame(k / 50))
    writer.flush()
    reader = Recorder(dir=tmp_path)
    reader.store.bounds()
    monkeypatch.setattr("pswamp_modules.recorder.store._stamp", lambda path: (0, 0))
    reader.store.bounds()  # indexed under the frozen stamp: its end is 0.98 s
    for k in range(50, 100):
        writer.run(frame(k / 50))
    writer.flush()
    assert len(reader.read_envelope(at(1), at(2), [F], points=100).times) == 50
