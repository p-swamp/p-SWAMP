"""Every history's thinned read (``SourceModule.read_envelope``), done in Python by ``thin`` unless the
store does it itself; and the ``PLAYER`` setting every playable history has."""

from __future__ import annotations

import math

import pytest
from support import HEADER, ListSource, at, frame

from pswamp_core.envelope import thin
from pswamp_core.settings import MissingSettingError
from pswamp_models.pmu import PmuHeader

A_F = ("A", "f", "f")
B_V = ("B", "V", "V_Magnitude")
NOWHERE = ("C", "f", "f")


def ramp(n: int) -> list:
    """``n`` frames at 20 Hz, each frequency 50 + i/1000."""
    return [frame(i / 20, f=50.0 + i / 1000) for i in range(n)]


def test_a_window_with_no_more_frames_than_points_comes_back_whole():
    got = ListSource(frames=ramp(40)).read_envelope(at(0.5), at(1.0), [A_F, B_V], points=10)
    assert got.bucket is None
    assert got.times == [at(i / 20).timestamp() for i in range(10, 20)]
    assert got.low == [[50.0 + i / 1000 for i in range(10, 20)], [400.0] * 10]
    assert got.low is got.high
    assert got.found == [True, True]


def test_more_frames_than_points_are_thinned_to_each_buckets_extremes():
    got = ListSource(frames=ramp(40)).read_envelope(at(0), at(2), [A_F], points=4)  # 0.5 s buckets, 10 frames each
    assert got.bucket == pytest.approx(0.5)
    assert got.times == pytest.approx([at(k / 2).timestamp() for k in range(4)])
    assert got.low[0] == pytest.approx([50.0 + 10 * k / 1000 for k in range(4)])
    assert got.high[0] == pytest.approx([50.0 + (10 * k + 9) / 1000 for k in range(4)])


def test_a_reply_is_never_longer_than_points():
    source = ListSource(frames=ramp(40))
    for points in (1, 3, 7, 39, 40, 41):
        assert len(source.read_envelope(at(0), at(2), [A_F], points=points).times) <= points


def test_a_bucket_with_no_frame_is_left_out():
    frames = [f for f in ramp(40) if not 0.5 <= f.timestamp.timestamp() - at(0).timestamp() < 1.0]
    got = thin(frames, at(0), at(2), [A_F], points=4)
    assert got.times == pytest.approx([at(0).timestamp(), at(1).timestamp(), at(1.5).timestamp()])


def test_a_nan_or_a_column_the_layout_has_not_is_none():
    nan = frame(0.0).model_copy(update={"values": [400.0, math.nan, 400.0, 50.0]})
    got = thin([nan, frame(0.05)], at(0), at(1), [A_F, NOWHERE], points=10)
    assert got.low == [[None, 50.0], [None, None]]
    assert got.found == [True, False]


def test_a_column_is_found_by_its_labels_across_layouts():
    moved = PmuHeader(
        station=list(reversed(HEADER.station)),
        channel=list(reversed(HEADER.channel)),
        measurement=list(reversed(HEADER.measurement)),
        units=list(reversed(HEADER.units)),
        data_rate=20.0,
    )
    got = thin([frame(0.0, f=49.0), frame(0.05, f=51.0, header=moved)], at(0), at(1), [A_F], points=10)
    assert got.low == [[49.0, 51.0]]


def test_frames_out_of_order_or_outside_the_window_are_handled():
    frames = ramp(40)
    got = thin(list(reversed(frames)), at(0.5), at(1.0), [A_F], points=100)
    assert got.times == [at(i / 20).timestamp() for i in range(10, 20)]


def test_points_and_the_window_are_checked():
    with pytest.raises(ValueError):
        thin([], at(0), at(1), [A_F], points=0)
    with pytest.raises(ValueError):
        thin([], at(1), at(1), [A_F], points=10)


def test_every_playable_history_has_a_player_setting():
    """``PLAYER``: whether a player may switch to it (the grid monitor's own past says not)."""
    assert ListSource().switchable
    assert not ListSource(player=False).switchable
    assert not ListSource(player="no").switchable
    assert "PLAYER" in {setting.setting for setting in ListSource.env_settings}


def test_the_player_setting_is_read_from_the_environment(monkeypatch):
    monkeypatch.setenv("PAST_PLAYER", "false")
    assert not ListSource.from_env("past").switchable
    monkeypatch.setenv("PAST_PLAYER", "maybe")
    with pytest.raises(MissingSettingError, match="PAST_PLAYER must be a valid bool"):
        ListSource.from_env("past")


def test_a_source_says_whether_it_thins_as_it_reads():
    assert not ListSource().thins_as_it_reads

    class Thinning(ListSource):
        name = "thinning-list"

        def read_envelope(self, start, end, columns, points):
            return thin(self.read(start, end), start, end, columns, points)

    assert Thinning().thins_as_it_reads
