"""Alarm captures (``grid_monitor.capture``): an alarm's measurements from before it was raised until
after it cleared, kept by the live grid's follower, and read back through the islanding app."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from pswamp_core.cim import SAMPLE_GRID, CimSettings, open_store
from pswamp_models.common import AlarmEvent, AppIdentity
from pswamp_models.islanding_detection import IslandingDetectionBody, IslandingDetectionResult
from pswamp_models.pmu import PmuFrame, PmuHeader

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
APP = AppIdentity(name="islanding-detection", uuid="app-1")
STATIONS = ["s0", "s1", "s2"]
HEADER = PmuHeader(
    station=[s for s in STATIONS for _ in range(3)],
    channel=["f", "V", "V"] * 3,
    measurement=["f", "V_Magnitude", "V_Angle"] * 3,
    units=["Hz", "kV", "deg"] * 3,
    data_rate=50.0,
)


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def frame(k: int, header: PmuHeader = HEADER, f: float | None = None) -> PmuFrame:
    """Frame ``k`` (50 per second): station i at 50 + i/100 Hz, 400 kV, i*10 degrees."""
    values = []
    for i in range(len(STATIONS)):
        values += [50.0 + i / 100 if f is None else f, 400.0, 10.0 * i]
    return PmuFrame(mRID="t", timestamp=at(k / 50), header=header, values=values)


def feed(grid, start: float, end: float, **kwargs) -> None:
    """Frames from ``start`` to ``end`` seconds, as the follower takes them."""
    for k in range(int(start * 50), int(end * 50)):
        grid.window.append(frame(k, **kwargs))
        grid.captures.take_latest(grid.window)


def assessment(seconds: float, islands: list[list[str]], window_s: float = 10.0) -> IslandingDetectionResult:
    return IslandingDetectionResult(
        timestamp=at(seconds),
        app=APP,
        parameters={"window_length_s": window_s, "mean_threshold": 0.05, "eval_freq": 1.0},
        result=IslandingDetectionBody(islands=islands, status="Emergency" if islands else "OK"),
    )


def alarm(seconds: float, kind: str = "init", uuid: str = "al-1") -> AlarmEvent:
    return AlarmEvent(timestamp=at(seconds), alarm_uuid=uuid, app=APP, type=kind, status="Emergency", message="x")


def test_a_capture_reaches_back_over_the_module_s_window_and_ends_after_the_alarm_clears():
    from grid_monitor.capture import POST_ROLL_S, PRE_ROLL_S
    from grid_monitor.live import LiveGrid

    grid = LiveGrid()
    feed(grid, 0, 3)
    grid.handle(assessment(3, []))  # healthy: in force when the capture starts
    feed(grid, 3, 12)
    grid.handle(assessment(12, []))
    feed(grid, 12, 20)
    grid.handle(assessment(20, [["s2"]], window_s=10))
    grid.handle(alarm(20))  # raised 10 s (the window) after what it is about

    capture = grid.captures.get("al-1")
    overview = capture.overview()
    assert overview.t[0] == pytest.approx(at(20 - 10 - PRE_ROLL_S).timestamp(), abs=0.02)
    assert overview.stations == STATIONS and overview.capturing and overview.t_alarm_end is None

    feed(grid, 20, 30)
    grid.handle(alarm(30, "not_critical"))
    feed(grid, 30, 30 + POST_ROLL_S + 2)
    overview = capture.overview()
    assert not overview.capturing and overview.t_alarm_end == pytest.approx(at(30).timestamp())
    assert overview.t[-1] == pytest.approx(at(30 + POST_ROLL_S).timestamp(), abs=0.02)
    assert overview.n_samples == len(overview.t)  # 35 s at 50 Hz: not thinned
    assert overview.f[2][0] == pytest.approx(50.02)

    # An instant: full resolution, phasors in volts and radians, the assessment in force then.
    instant = capture.at(at(25.01).timestamp())
    assert instant.t == pytest.approx(at(25.0).timestamp(), abs=0.001)
    assert [p.mag for p in instant.phasors] == [400e3] * 3
    assert instant.phasors[1].ang == pytest.approx(np.radians(10.0), abs=1e-6)
    assert [p.island for p in instant.phasors] == [0, 0, 1]
    assert instant.islanding.t == pytest.approx(at(20).timestamp())
    assert capture.at(at(6).timestamp()).islanding.t == pytest.approx(at(3).timestamp())  # in force at the start
    assert capture.at(at(15).timestamp()).islanding.t == pytest.approx(at(12).timestamp())
    assert capture.at(None).t == overview.t[-1]


def test_a_long_capture_is_thinned_and_keeps_its_spikes():
    from grid_monitor.capture import OVERVIEW_POINTS, Capture
    from grid_monitor.window import MeasurementWindow

    window = MeasurementWindow(30)
    window.append(frame(0))
    capture = Capture("al-1", "islanding-detection", at(0).timestamp(), 0.0, window)
    for k in range(1, 60 * 50):
        window.append(frame(k, f=53.0 if k == 1234 else None))
        capture.take_latest(window)
    overview = capture.overview()
    assert overview.n_samples == 60 * 50 and len(overview.t) == OVERVIEW_POINTS
    assert max(overview.f[0]) == 53.0 and min(overview.f[0]) == 50.0
    assert capture.at(at(1234 / 50).timestamp()).frequencies[0] == 53.0  # full resolution


def test_captures_go_with_their_alarms_and_a_new_layout_ends_one():
    from grid_monitor.live import LiveGrid
    from pswamp_web.stores import AlarmStore

    grid = LiveGrid()
    grid.alarms = AlarmStore(limit=2)
    feed(grid, 0, 2)
    for i in range(3):
        grid.handle(alarm(2, uuid=f"al-{i}"))
    assert grid.captures.get("al-0") is None and len(grid.captures) == 2  # gone with its alarm

    other = PmuHeader(**{**HEADER.model_dump(), "units": ["Hz", "V", "deg"] * 3})  # another layout
    feed(grid, 2, 3, header=other)
    assert not grid.captures.get("al-2").capturing


# --- the endpoints --------------------------------------------------------------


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


def test_an_alarm_s_capture_is_read_over_http(server):
    from grid_monitor.live import LIVE

    assert server.get("/api/time-window/channels").status_code == 200  # the live grid is streaming
    now = datetime.now(timezone.utc)
    LIVE.handle(AlarmEvent(timestamp=now, alarm_uuid="al-http", app=APP, type="init", status="Emergency", message="x"))

    overview = server.get("/api/islanding/alarms/al-http/capture").json()
    assert set(overview["stations"]) == {"Alpha_400", "Beta_400", "Gamma_400", "Gamma_132"}
    assert overview["capturing"] and overview["n_samples"] > 0 and len(overview["f"]) == 4
    instant = server.get("/api/islanding/alarms/al-http/capture/at").json()
    alpha = next(p for p in instant["phasors"] if p["station"] == "Alpha_400")
    assert 0.95 * 400e3 < alpha["mag"] < 1.05 * 400e3
    assert server.get(f"/api/islanding/alarms/al-http/capture/at?t={overview['t'][0]}").json()["t"] == pytest.approx(
        overview["t"][0], abs=0.001
    )
    assert server.get("/api/islanding/alarms/no-such/capture").status_code == 404
