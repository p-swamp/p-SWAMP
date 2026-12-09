"""A recorder of records, not frames (ADR-019): alarms kept for an age, read back after a restart."""

import os
import time
from datetime import UTC, datetime, timedelta

from pswamp_models.common import AlarmAction, AlarmEvent, AppIdentity, recordable_models
from pswamp_models.pmu import PmuFrame, PmuHeader
from pswamp_modules.recorder import Recorder
from pswamp_modules.recorder import store as store_module

T0 = datetime(2026, 3, 14, 13, 5, tzinfo=UTC)
DAY = 86_400
HEADER = PmuHeader(station=["3000"], channel=["f"], measurement=["f"], units=["Hz"], data_rate=50.0)


def alarm(i: int, type: str = "init") -> AlarmEvent:
    return AlarmEvent(
        timestamp=T0 + timedelta(minutes=i),
        alarm_uuid=f"a{i}",
        app=AppIdentity(name="islanding-detection", uuid="u"),
        type=type,
        status="Alert" if type == "init" else "OK",
        message=f"alarm {i}",
    )


def age(path, days: float) -> None:
    """Make ``path`` look last written ``days`` ago."""
    then = time.time() - days * DAY
    os.utime(path, (then, then))


def test_an_alarm_is_recordable():
    assert recordable_models()["alarm.event"] is AlarmEvent


def test_a_recorder_of_alarms_alone_keeps_them_and_has_no_frames_to_play(tmp_path):
    recorder = Recorder(dir=tmp_path, messages="AlarmEvent")
    assert recorder.input_models() == (AlarmEvent,)
    events = [alarm(0), alarm(1), alarm(0, "not_critical")]
    for each in events:
        recorder.run(each)
    recorder.flush()
    assert list(recorder.read_messages(topics=["alarm.event"])) == sorted(events, key=lambda e: e.timestamp)
    assert list(recorder.read()) == []
    assert recorder.coverage() is None


def test_alarms_since_a_cutoff_are_read_back_by_the_next_process(tmp_path):
    first = Recorder(dir=tmp_path, messages="AlarmEvent")
    for i in range(5):
        first.run(alarm(i))
    first.flush()
    restarted = Recorder(dir=tmp_path, messages="AlarmEvent")
    got = list(restarted.read_messages(T0 + timedelta(minutes=3), topics=["alarm.event"]))
    assert [e.alarm_uuid for e in got] == ["a3", "a4"]


def test_frames_and_alarms_in_one_recorder_are_read_apart(tmp_path):
    recorder = Recorder(dir=tmp_path, messages="PmuFrame,AlarmEvent")
    frame = PmuFrame(timestamp=T0, mRID="t", header=HEADER, values=[50.0])
    recorder.run(frame)
    recorder.run(alarm(1))
    recorder.flush()
    assert list(recorder.read()) == [frame]
    assert list(recorder.read_messages(topics=["alarm.event"])) == [alarm(1)]


def note(i: int) -> AlarmAction:
    return AlarmAction(
        timestamp=T0 + timedelta(minutes=i, seconds=30), alarm_uuid=f"a{i}", type="user_message", message="seen", client_id="1"
    )


def test_a_recorder_of_two_classes_reads_one_while_the_other_has_none_yet(tmp_path):
    # Each class is read by a query of its own, merged by time: on one connection, the reader
    # of the class with no table yet dropped the other's result set (a 500 from the history).
    recorder = Recorder(dir=tmp_path, messages="AlarmEvent,AlarmAction")
    events = [alarm(i) for i in range(3)]
    for each in events:
        recorder.run(each)
    recorder.flush()
    assert list(recorder.read_messages()) == events


def test_two_classes_in_one_segment_are_read_back_interleaved_by_time(tmp_path):
    recorder = Recorder(dir=tmp_path, messages="AlarmEvent,AlarmAction")
    written = [m for i in range(3) for m in (alarm(i), note(i))]
    for each in written:
        recorder.run(each)
    recorder.flush()
    assert list(recorder.read_messages()) == written


def test_a_segment_last_written_longer_ago_than_max_age_goes(tmp_path):
    recorder = Recorder(dir=tmp_path, messages="AlarmEvent", roll_hours=0.00001, max_age_days=30)
    for i in range(3):
        recorder.run(alarm(i * 10))  # ten minutes apart: a segment each
    recorder.flush()
    old, recent, newest = recorder.store.segments()
    age(old, 31)
    age(recent, 29)
    recorder.run(alarm(40))
    recorder.flush()
    assert old not in recorder.store.segments()
    assert recent in recorder.store.segments() and newest in recorder.store.segments()


def test_without_max_age_an_old_segment_stays(tmp_path):
    recorder = Recorder(dir=tmp_path, messages="AlarmEvent", roll_hours=0.00001)
    recorder.run(alarm(0))
    recorder.run(alarm(10))
    recorder.flush()
    old = recorder.store.segments()[0]
    age(old, 3650)
    recorder.run(alarm(20))
    recorder.flush()
    assert old in recorder.store.segments()


def test_the_open_segment_stays_however_old(tmp_path, monkeypatch):
    recorder = Recorder(dir=tmp_path, messages="AlarmEvent", max_age_days=1)
    recorder.run(alarm(0))
    recorder.flush()
    (only,) = recorder.store.segments()
    age(only, 10)
    monkeypatch.setattr(store_module, "AGE_SWEEP_SECONDS", 0.0)
    recorder.flush()
    assert recorder.store.segments() == [only]


def test_age_is_swept_while_nothing_is_written(tmp_path, monkeypatch):
    """A recorder of alarms may go days without one: its idle flushes still expire what is old."""
    recorder = Recorder(dir=tmp_path, messages="AlarmEvent", roll_hours=0.00001, max_age_days=1)
    recorder.run(alarm(0))
    recorder.run(alarm(10))
    recorder.flush()
    old = recorder.store.segments()[0]
    age(old, 2)
    monkeypatch.setattr(store_module, "AGE_SWEEP_SECONDS", 0.0)
    recorder.flush()  # nothing buffered
    assert old not in recorder.store.segments()


def test_an_idle_flush_sweeps_at_most_every_age_sweep_seconds(tmp_path):
    recorder = Recorder(dir=tmp_path, messages="AlarmEvent", roll_hours=0.00001, max_age_days=1)
    recorder.run(alarm(0))
    recorder.run(alarm(10))
    recorder.flush()  # swept just now, with something to write
    old = recorder.store.segments()[0]
    age(old, 2)
    recorder.flush()  # nothing buffered, and a sweep less than a minute ago
    assert old in recorder.store.segments()


def test_a_restarted_store_sweeps_age_at_its_first_idle_flush(tmp_path):
    first = Recorder(dir=tmp_path, messages="AlarmEvent", roll_hours=0.00001)
    first.run(alarm(0))
    first.run(alarm(10))
    first.flush()
    for path in first.store.segments():
        age(path, 400)
    restarted = Recorder(dir=tmp_path, messages="AlarmEvent", max_age_days=365)
    restarted.flush()
    assert restarted.store.segments() == []
