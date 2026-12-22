"""A past window of the time window (ADR-019, step 5): ``GET /api/time-window/history`` reads the grid
monitor's recorder of frames (``frames``, opt-in), thinned to the points a chart can show."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest
from pswamp_core.cim import SAMPLE_GRID, CimSettings, open_store
from pswamp_models.pmu import PmuFrame, PmuHeader
from pswamp_modules.recorder import Recorder

T0 = datetime(2026, 3, 14, 13, 5, tzinfo=UTC)
HEADER = PmuHeader(station=["Alpha_400", "Alpha_400"], channel=["V", "f"], measurement=["V_Magnitude", "f"], units=["pu", "Hz"], data_rate=50.0)
F = "Alpha_400|f|f"
V = "Alpha_400|V|V_Magnitude"
#: The grid monitor's sources with a recorder of frames beside them, as docker-compose.recording.yml has it.
WITH_FRAMES = "rtsim:rtsim-from-cim,records:recorder,results:recorder,frames:recorder"


def iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


@pytest.fixture
def frames_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("GRID_MONITOR_SOURCES", WITH_FRAMES)
    monkeypatch.setenv("GRID_MONITOR_PAST_FRAMES", "frames")
    monkeypatch.setenv("FRAMES_DIR", str(tmp_path / "frames"))
    monkeypatch.setenv("FRAMES_FEED", "rtsim")
    return tmp_path / "frames"


@pytest.fixture
def client():
    """The app without its lifespan: the endpoint reads only the recording, not the live grid."""
    from fastapi.testclient import TestClient

    import server as server_module

    return TestClient(server_module.app)


@pytest.fixture
def recording(frames_dir):
    writer = Recorder("frames", dir=frames_dir)
    for i in range(500):  # 10 s
        writer.run(PmuFrame(timestamp=T0 + timedelta(milliseconds=20 * i), mRID="t", header=HEADER, values=[1.0 + i / 1000, 50.0]))
    writer.flush()


def get(client, start, end, *keys, points=None):
    params = [("start", iso(start)), ("end", iso(end)), *(("channels", key) for key in keys)]
    if points is not None:
        params.append(("points", str(points)))
    return client.get("/api/time-window/history", params=params)


def test_a_short_window_comes_back_frame_by_frame(client, recording):
    reply = get(client, T0, T0 + timedelta(seconds=1), V, F)
    assert reply.status_code == 200
    body = reply.json()
    assert body["bucket_s"] is None and body["low"] is None
    assert len(body["t"]) == 50 and body["t"][1] - body["t"][0] == pytest.approx(0.02)
    assert body["series"][0][:2] == [1.0, 1.001] and body["series"][1][0] == 50.0
    assert body["channels"] == [V, F] and body["missing"] == []


def test_a_long_window_comes_back_as_each_bucket_s_extremes(client, recording):
    body = get(client, T0, T0 + timedelta(seconds=10), V, points=10).json()
    assert body["bucket_s"] == pytest.approx(1.0) and body["series"] is None
    assert len(body["t"]) == 10
    assert body["low"][0][0] == 1.0 and body["high"][0][0] == 1.049
    assert body["high"][0][-1] == 1.499


def test_a_key_no_layout_has_is_said_to_be_missing(client, recording):
    body = get(client, T0, T0 + timedelta(seconds=1), V, "Nowhere_400|f|f").json()
    assert body["missing"] == ["Nowhere_400|f|f"]
    assert body["series"][1] == [None] * 50


def test_what_is_not_a_window_is_refused(client, recording):
    assert get(client, T0, T0 - timedelta(seconds=1), V).status_code == 422
    assert get(client, T0.replace(tzinfo=None), T0.replace(tzinfo=None) + timedelta(seconds=1), V).status_code == 422
    assert get(client, T0, T0 + timedelta(seconds=1), "not a key").status_code == 422
    assert get(client, T0, T0 + timedelta(seconds=1)).status_code == 422
    assert get(client, T0, T0 + timedelta(seconds=1), V, points=0).status_code == 422
    assert get(client, T0, T0 + timedelta(seconds=1), *[V] * 60, points=20_000).status_code == 413


def test_without_a_recorder_of_frames_there_is_no_past(client, monkeypatch):
    monkeypatch.delenv("GRID_MONITOR_SOURCES", raising=False)
    assert get(client, T0, T0 + timedelta(seconds=1), V).status_code == 404


def test_the_live_grid_s_frames_are_recorded_and_read_back(frames_dir, monkeypatch):
    """End to end: the recorder of frames on the simulation's shared run, read through the endpoint
    by the keys the live channel catalogue gives."""
    monkeypatch.delenv("PSWAMP_TRANSPORT", raising=False)
    monkeypatch.delenv("PSWAMP_CIM_URL", raising=False)
    monkeypatch.setenv("FRAMES_FLUSH_SECONDS", "0.2")
    from fastapi.testclient import TestClient

    import server as server_module

    try:
        with TestClient(server_module.app) as server:
            started = datetime.now(UTC)
            catalogue = server.get("/api/time-window/channels").json()["channels"]
            keys = [c["key"] for c in catalogue if c["measurement"] == "f"][:2]
            assert keys
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                body = get(server, started - timedelta(seconds=60), datetime.now(UTC), *keys, points=100).json()
                if body.get("t"):
                    break
                time.sleep(0.2)
            else:
                raise AssertionError("no frame recorded in time")
            assert body["missing"] == []
            assert all(len(values) == len(body["t"]) for values in (body["series"] or body["low"]))
            assert len(body["t"]) <= 100
    finally:
        open_store(CimSettings(cim_path=SAMPLE_GRID)).reset()


def test_any_history_can_hold_the_past_s_frames_and_is_thinned_alike(client, monkeypatch):
    """Not only a recorder: a history with no store of its own to thin in (a remote one, say) is read
    and thinned in Python (``SourceModule.read_envelope``), and answers in the same shape."""
    monkeypatch.setenv("GRID_MONITOR_SOURCES", "rtsim:rtsim-from-cim,records:recorder,results:recorder,past:synthetic-history")
    monkeypatch.setenv("GRID_MONITOR_PAST_FRAMES", "past")
    start = datetime(2025, 10, 1, tzinfo=UTC)
    whole = get(client, start, start + timedelta(seconds=1), "3000|f|f")
    assert whole.status_code == 200, whole.text
    assert whole.json()["bucket_s"] is None and len(whole.json()["t"]) == 50
    thinned = get(client, start, start + timedelta(seconds=60), "3000|f|f", "nowhere|f|f", points=30).json()
    assert thinned["bucket_s"] == pytest.approx(2.0) and len(thinned["t"]) == 30
    assert all(low <= high for low, high in zip(thinned["low"][0], thinned["high"][0]))
    assert thinned["missing"] == ["nowhere|f|f"]


def test_the_coverage_is_the_span_of_the_recorded_frames(client, recording):
    body = client.get("/api/time-window/coverage").json()
    assert body["start"] == pytest.approx(T0.timestamp())
    assert T0.timestamp() + 9.98 - 1e-3 <= body["end"] <= T0.timestamp() + 10.0 + 1e-3


def test_an_empty_recorder_covers_nothing(client, frames_dir):
    assert client.get("/api/time-window/coverage").json() == {"start": None, "end": None}


def test_without_a_source_of_the_past_s_frames_there_is_no_coverage(client, monkeypatch):
    monkeypatch.delenv("GRID_MONITOR_PAST_FRAMES", raising=False)
    assert client.get("/api/time-window/coverage").status_code == 404


def test_any_history_holding_the_past_s_frames_says_what_it_covers(client, monkeypatch):
    monkeypatch.setenv("GRID_MONITOR_SOURCES", "rtsim:rtsim-from-cim,records:recorder,results:recorder,past:synthetic-history")
    monkeypatch.setenv("GRID_MONITOR_PAST_FRAMES", "past")
    assert client.get("/api/time-window/coverage").json()["start"] == datetime(2025, 10, 1, tzinfo=UTC).timestamp()


def test_a_replayed_history_is_drawn_by_name(client, monkeypatch):
    """The navigator draws the history a browser replays (``source``), not only the past's frames."""
    monkeypatch.setenv("GRID_MONITOR_SOURCES", "rtsim:rtsim-from-cim,records:recorder,results:recorder,remote:synthetic-history")
    start = datetime(2025, 10, 1, tzinfo=UTC)
    params = [("start", iso(start)), ("end", iso(start + timedelta(seconds=1))), ("channels", "3000|f|f"), ("source", "remote")]
    reply = client.get("/api/time-window/history", params=params)
    assert reply.status_code == 200 and len(reply.json()["t"]) == 50
    unknown = client.get("/api/time-window/history", params=[*params[:3], ("source", "nowhere")])
    assert unknown.status_code == 404 and "nowhere" in unknown.json()["detail"]
    live = client.get("/api/time-window/history", params=[*params[:3], ("source", "rtsim")])
    assert live.status_code == 404  # a live source holds no window


def test_a_source_that_reads_every_frame_to_draw_is_held_to_a_short_window(client, monkeypatch, recording):
    monkeypatch.setenv("GRID_MONITOR_SOURCES", WITH_FRAMES + ",remote:synthetic-history")
    start = datetime(2025, 10, 1, tzinfo=UTC)
    hour = [("start", iso(start)), ("end", iso(start + timedelta(hours=1))), ("channels", "3000|f|f"), ("source", "remote")]
    refused = client.get("/api/time-window/history", params=hour)
    assert refused.status_code == 413 and "at most 0:02:00" in refused.json()["detail"]
    # The recorder thins as it reads: an hour of it is one query.
    assert get(client, T0 - timedelta(minutes=30), T0 + timedelta(minutes=30), F).status_code == 200
