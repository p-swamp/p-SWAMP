"""The recorder's thinned read: some columns of a window, at most ``points`` long."""

import math
from datetime import UTC, datetime, timedelta

import pytest
from pswamp_core.sources import SourceModule
from pswamp_models.pmu import PmuFrame, PmuHeader
from pswamp_modules.recorder import Recorder

T0 = datetime(2026, 3, 14, 13, 5, tzinfo=UTC)
V = ("3000", "V", "V_Magnitude")
F = ("3000", "f", "f")
HEADER = PmuHeader(station=["3000", "3000"], channel=["V", "f"], measurement=["V_Magnitude", "f"], units=["kV", "Hz"], data_rate=50.0)
#: The same columns the other way round, and one more: what a rebuilt model may do to a layout.
MOVED = PmuHeader(
    station=["3000", "3000", "3020"], channel=["f", "V", "f"], measurement=["f", "V_Magnitude", "f"], units=["Hz", "kV", "Hz"], data_rate=50.0
)


def at(i: int) -> datetime:
    return T0 + timedelta(milliseconds=20 * i)


def frame(i: int, header: PmuHeader = HEADER) -> PmuFrame:
    v, f = 420.0 + i, 50.0 + i / 1000
    values = [v, f] if header is HEADER else [f, v, 49.0]
    return PmuFrame(timestamp=at(i), mRID="test", header=header, values=values)


def recorded(tmp_path, frames) -> Recorder:
    writer = Recorder(dir=tmp_path)
    for each in frames:
        writer.run(each)
    writer.flush()
    return Recorder(dir=tmp_path)


def test_a_window_with_few_frames_comes_back_whole(tmp_path):
    recorder = recorded(tmp_path, [frame(i) for i in range(20)])
    got = recorder.read_envelope(at(5), at(15), [F, V], points=100)
    assert got.bucket is None
    assert got.times == [at(i).timestamp() for i in range(5, 15)]
    assert got.low == [[50.0 + i / 1000 for i in range(5, 15)], [420.0 + i for i in range(5, 15)]]
    assert got.low is got.high
    assert got.found == [True, True]


def test_a_long_window_is_thinned_to_the_extremes_of_each_bucket(tmp_path):
    recorder = recorded(tmp_path, [frame(i) for i in range(100)])  # 2 s at 50 Hz
    got = recorder.read_envelope(at(0), at(100), [V], points=10)
    assert got.bucket == pytest.approx(0.2)
    assert len(got.times) == 10
    assert got.times[1] == pytest.approx(at(10).timestamp())
    assert got.low[0] == [420.0 + 10 * k for k in range(10)]
    assert got.high[0] == [429.0 + 10 * k for k in range(10)]


def test_a_reply_is_never_longer_than_points(tmp_path):
    recorder = recorded(tmp_path, [frame(i) for i in range(100)])
    for points in (1, 3, 7, 99):
        got = recorder.read_envelope(at(0), at(100), [V], points=points)
        assert len(got.times) <= points
        assert min(got.low[0]) == 420.0 and max(got.high[0]) == 519.0


def test_nan_and_missing_values_count_for_neither_extreme(tmp_path):
    frames = [frame(i) for i in range(10)]
    frames[3] = PmuFrame(timestamp=at(3), mRID="test", header=HEADER, values=[math.nan, None])
    frames[4] = PmuFrame(timestamp=at(4), mRID="test", header=HEADER, values=[1e9, None])
    recorder = recorded(tmp_path, frames)
    got = recorder.read_envelope(at(0), at(10), [V, F], points=2)
    assert got.high[0] == [1e9, 429.0]
    assert got.low[1] == [50.0, 50.005]


def test_a_column_is_found_by_its_labels_in_every_layout(tmp_path):
    frames = [frame(i) for i in range(5)] + [frame(i, MOVED) for i in range(5, 10)]
    recorder = recorded(tmp_path, frames)
    other = ("3020", "f", "f")
    got = recorder.read_envelope(at(0), at(10), [V, other, ("9999", "f", "f")], points=100)
    assert got.low[0] == [420.0 + i for i in range(10)]
    assert got.low[1] == [None] * 5 + [49.0] * 5
    assert got.found == [True, True, False]


def test_a_bucket_two_segments_share_is_folded_into_one(tmp_path):
    frames = [frame(i) for i in range(5)] + [frame(i, MOVED) for i in range(5, 10)]  # a new segment at frame 5
    recorder = recorded(tmp_path, frames)
    assert len(recorder.store.segments()) == 2
    got = recorder.read_envelope(at(0), at(10), [V], points=1)
    assert got.times == [at(0).timestamp()]
    assert (got.low[0], got.high[0]) == ([420.0], [429.0])


def test_an_empty_window_is_empty(tmp_path):
    recorder = recorded(tmp_path, [frame(i) for i in range(10)])
    got = recorder.read_envelope(at(50), at(60), [V], points=10)
    assert got.times == [] and got.low == [[]]
    assert Recorder(dir=tmp_path / "none").read_envelope(at(0), at(10), [V], points=10).found == [False]


def test_a_recorder_of_no_frames_has_no_envelope(tmp_path):
    recorder = Recorder(dir=tmp_path, messages=["alarm.event"])
    got = recorder.read_envelope(at(0), at(10), [V], points=10)
    assert got.times == [] and got.found == [False]


def test_a_window_must_be_one(tmp_path):
    recorder = Recorder(dir=tmp_path)
    with pytest.raises(ValueError):
        recorder.read_envelope(at(10), at(0), [V], points=10)
    with pytest.raises(ValueError):
        recorder.read_envelope(at(0), at(10), [V], points=0)


def _plain(envelope):
    """An envelope with NaN as ``None`` (DuckDB's every-frame read hands a NaN back as it is)."""
    def clean(column):
        return [None if value is None or math.isnan(value) else round(value, 9) for value in column]
    return (clean(envelope.times), [clean(c) for c in envelope.low], [clean(c) for c in envelope.high], envelope.bucket, envelope.found)


@pytest.mark.parametrize(("first", "last", "points"), [(5, 15, 100), (0, 100, 10), (3, 97, 7), (0, 100, 1), (10, 60, 50)])
def test_duckdb_thins_as_any_other_history_would(tmp_path, first, last, points):
    """The recorder's DuckDB read and the Python one every history has (``SourceModule.read_envelope``)
    give the same answer, across a layout that moves its columns: a past window reads alike from any store."""
    recorder = recorded(tmp_path, [frame(i) for i in range(50)] + [frame(i, MOVED) for i in range(50, 100)])
    columns = [F, V, ("3020", "f", "f"), ("9999", "f", "f")]
    fast = recorder.read_envelope(at(first), at(last), columns, points)
    plain = SourceModule.read_envelope(recorder, at(first), at(last), columns, points)
    assert _plain(fast) == _plain(plain)
