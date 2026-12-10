"""The grid monitor's alarms as records (ADR-019): an operator's action is a message on the run, the
pipeline's ``records`` recorder keeps both, and the alarm list is restored from it at start."""

from __future__ import annotations

import functools
import time
from datetime import UTC, datetime, timedelta

import pytest
from pswamp_core.cim import SAMPLE_GRID, CimSettings, open_store
from pswamp_models.common import AlarmAction, AlarmEvent, AppIdentity
from pswamp_models.islanding_detection import IslandingDetectionBody, IslandingDetectionResult
from pswamp_modules.recorder import Recorder

APP = AppIdentity(name="islanding-detection", uuid="old-instance")
NOW = datetime.now(UTC)


def alarm(uuid: str, at: datetime, type: str = "init") -> AlarmEvent:
    return AlarmEvent(
        timestamp=at, alarm_uuid=uuid, app=APP, type=type, status="Alert" if type == "init" else "OK", message=uuid,
        subject={"island": 1} if type == "init" else None,
    )  # fmt: skip


def action(uuid: str, at: datetime, type: str = "acknowledge") -> AlarmAction:
    return AlarmAction(timestamp=at, alarm_uuid=uuid, type=type, message="Seen.", client_id="77")


def assessment(uuid: str) -> IslandingDetectionResult:
    body = IslandingDetectionBody(header_id="h", islands=[], main_mean_freq=50.0, unassigned=[], status="OK")
    return IslandingDetectionResult(
        timestamp=datetime.now(UTC), app=APP.model_copy(update={"uuid": uuid}), parameters={}, result=body
    )


def record(*messages) -> None:
    """Keep ``messages`` as the pipeline's ``records`` recorder of an earlier server would have."""
    from grid_monitor.live import ALARM_TOPICS, RECORDS, PIPELINE

    recorder = PIPELINE.sources.build(RECORDS)
    assert set(ALARM_TOPICS) <= {model.topic_name() for model in recorder.input_models()}
    for message in messages:
        recorder.run(message)
    recorder.flush()


# --- the alarm list, fed messages ---------------------------------------------


def test_an_action_is_applied_when_heard_and_an_unknown_alarm_s_is_not():
    from grid_monitor.live import LiveGrid

    grid = LiveGrid()
    grid.handle(alarm("a1", NOW))
    grid.handle(action("a1", NOW + timedelta(seconds=1)))
    grid.handle(action("nope", NOW))
    [a] = grid.alarm_list()
    assert a.status == "acknowledged" and [e.type for e in a.events] == ["init", "acknowledge"]


def test_an_event_heard_twice_is_applied_once():
    from grid_monitor.live import LiveGrid

    grid = LiveGrid()
    for _ in range(2):
        grid.handle(alarm("a1", NOW))
        grid.handle(action("a1", NOW + timedelta(seconds=1)))
    [a] = grid.alarm_list()
    assert len(a.events) == 2


# --- restored at start -------------------------------------------------------------


async def test_the_alarm_list_is_restored_from_the_records_and_an_open_alarm_is_cleared_when_its_module_speaks():
    from grid_monitor.live import RESTORE_HOURS, LiveGrid

    long_ago = NOW - timedelta(hours=RESTORE_HOURS + 1)
    record(
        alarm("old", long_ago),
        alarm("open", NOW - timedelta(minutes=5)),
        action("open", NOW - timedelta(minutes=4)),
        alarm("closed", NOW - timedelta(minutes=3)),
        alarm("closed", NOW - timedelta(minutes=2), "not_critical"),
    )
    grid = LiveGrid()
    assert await grid.restore() == 4  # the one older than RESTORE_HOURS is history, not the list
    alarms = {a.uuid: a for a in grid.alarm_list()}
    assert set(alarms) == {"open", "closed"}
    assert alarms["open"].status == "acknowledged" and alarms["open"].subject == {"island": 1}
    assert alarms["open"].dashboard == "islanding"  # from the pipeline file, before the module is heard
    assert alarms["closed"].status == "not_critical"

    grid.handle(assessment("new-instance"))  # the restarted run's module: the old one will never clear it
    alarms = {a.uuid: a for a in grid.alarm_list()}
    assert alarms["open"].status == "not_critical"
    assert alarms["open"].events[-1].message == "Alarm cleared: the server was restarted."


async def test_nothing_recorded_restores_nothing():
    from grid_monitor.live import LiveGrid

    grid = LiveGrid()
    assert await grid.restore() == 0 and grid.alarm_list() == []


async def test_the_history_reads_further_back_than_the_list():
    from grid_monitor.live import RESTORE_HOURS, LiveGrid

    long_ago = NOW - timedelta(hours=RESTORE_HOURS + 1)
    record(alarm("old", long_ago), action("old", long_ago + timedelta(seconds=5)), alarm("new", NOW))
    grid = LiveGrid()
    history = await grid.alarm_history(long_ago - timedelta(minutes=1), long_ago + timedelta(minutes=1), 100)
    assert [(a.uuid, a.status, a.dashboard) for a in history] == [("old", "acknowledged", "islanding")]


def test_a_pipeline_file_s_source_settings_reach_the_recorder(monkeypatch):
    from grid_monitor.live import RECORDS, PIPELINE

    recorder = PIPELINE.sources.build(RECORDS)
    assert isinstance(recorder, Recorder)
    assert recorder.settings.feed == "rtsim" and recorder.settings.max_age_days == 365
    monkeypatch.setenv("RECORDS_MAX_AGE_DAYS", "7")  # the environment still wins
    assert PIPELINE.sources.build(RECORDS).settings.max_age_days == 7


# --- end to end ------------------------------------------------------------------


@pytest.fixture
def server(monkeypatch):
    monkeypatch.delenv("PSWAMP_TRANSPORT", raising=False)
    monkeypatch.delenv("PSWAMP_CIM_URL", raising=False)
    monkeypatch.delenv("GRID_MONITOR_SOURCES", raising=False)
    from fastapi.testclient import TestClient

    import server as server_module

    with TestClient(server_module.app) as client:
        yield client
    open_store(CimSettings(cim_path=SAMPLE_GRID)).reset()


def until(check, timeout: float = 15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := check():
            return result
        time.sleep(0.1)
    raise AssertionError("not in time")


def test_an_alarm_and_its_acknowledgement_are_recorded_and_read_back(server):
    from grid_monitor.live import ALARM_TOPICS, KEY, LIVE, PIPELINE, RECORDS
    from shared import transport

    raised = alarm("e2e", datetime.now(UTC))
    # As a module on the live run publishes it.
    server.portal.call(functools.partial(transport().publish, raised, app=PIPELINE.app, key=KEY))
    until(lambda: "e2e" in LIVE.alarms)
    assert server.post("/api/islanding/alarms/e2e/acknowledge?client_id=5103").status_code == 200
    until(lambda: LIVE.alarm_list()[0].status == "acknowledged")

    reader = PIPELINE.sources.build(RECORDS)
    kept = until(lambda: (got := list(reader.read_messages(topics=ALARM_TOPICS))) and len(got) >= 2 and got)
    assert [type(m).__name__ for m in kept] == ["AlarmEvent", "AlarmAction"]
    assert kept[1].client_id == "5103"

    history = server.get("/api/islanding/alarms/history").json()["alarms"]
    assert [(a["uuid"], a["status"]) for a in history] == [("e2e", "acknowledged")]
    assert server.get("/api/islanding/alarms/history?start=2026-01-02T00:00:00Z&end=2026-01-01T00:00:00Z").status_code == 422


def test_the_alarm_list_survives_a_restart_of_the_server(monkeypatch):
    monkeypatch.delenv("PSWAMP_TRANSPORT", raising=False)
    monkeypatch.delenv("PSWAMP_CIM_URL", raising=False)
    monkeypatch.delenv("GRID_MONITOR_SOURCES", raising=False)
    from fastapi.testclient import TestClient
    from grid_monitor.live import KEY, LIVE, PIPELINE
    from shared import transport

    import server as server_module

    try:
        with TestClient(server_module.app) as first:
            raised = alarm("survivor", datetime.now(UTC))
            first.portal.call(functools.partial(transport().publish, raised, app=PIPELINE.app, key=KEY))
            until(lambda: "survivor" in LIVE.alarms)
            assert first.post("/api/islanding/alarms/survivor/annotate?client_id=9", json={"message": "Looking."}).status_code == 200
            until(lambda: LIVE.alarm_list()[0].events[-1].message == "Looking.")
        # Shut down: the recorder flushed on teardown. The same folder, a new process's state:
        with TestClient(server_module.app) as second:
            [restored] = [a for a in LIVE.alarm_list() if a.uuid == "survivor"]
            assert [e.message for e in restored.events][:2] == ["survivor", "Looking."]
            with second.websocket_connect("/api/islanding/ws?client_id=9") as ws:
                sent = ws.receive_json()["alarms"]["alarms"]
                assert "survivor" in [a["uuid"] for a in sent]
    finally:
        open_store(CimSettings(cim_path=SAMPLE_GRID)).reset()
