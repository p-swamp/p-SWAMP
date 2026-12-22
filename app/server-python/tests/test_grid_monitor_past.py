"""The grid monitor's panels at a past time (ADR-019, step 5): each ``GET /api/<panel>/past?at=`` folds
what the pipeline recorded up to ``at`` as the live follower folds it as it comes."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pytest
from pswamp_models.common import AppIdentity
from pswamp_models.islanding_detection import IslandGroup, IslandingDetectionBody, IslandingDetectionResult
from pswamp_models.line_outage import LineOutageBody, LineOutageChange, LineOutageResult, MeasuredCurrent
from pswamp_models.n4sid import ModeEstimate, ModeEstimationBody, ModeEstimationResult
from pswamp_models.pmu import PmuFrame, PmuHeader
from pswamp_modules.recorder import Recorder

T0 = datetime(2026, 3, 14, 13, 5, tzinfo=UTC)
STATIONS = ["s0", "s1", "s2"]
#: Per station: its frequency, and its voltage's magnitude (kV) and angle (degrees).
HEADER = PmuHeader(
    station=[s for s in STATIONS for _ in range(3)],
    channel=["f", "V", "V"] * len(STATIONS),
    measurement=["f", "V_Magnitude", "V_Angle"] * len(STATIONS),
    units=["Hz", "kV", "deg"] * len(STATIONS),
    data_rate=50.0,
)
WITH_FRAMES = "rtsim:rtsim-from-cim,records:recorder,results:recorder,frames:recorder"
RESULT_TOPICS = ["islanding.detection.result", "line.outage.result", "mode.estimation.result", "mode.bank.result"]


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def islanding(t: float, islands: list[list[str]]) -> IslandingDetectionResult:
    return IslandingDetectionResult(
        timestamp=at(t),
        app=AppIdentity(name="islanding-detection", uuid="i-1"),
        parameters={"window_length_s": 10.0},
        result=IslandingDetectionBody(
            header_id=HEADER.header_id,
            islands=[IslandGroup(stations=group, mean_freq=50.5) for group in islands],
            main_mean_freq=50.0,
            unassigned=[],
            status="Emergency" if islands else "OK",
        ),
    )


def outage(t: float, tripped: list[str], out: list[str]) -> LineOutageResult:
    current = lambda channel: MeasuredCurrent(station="s0", channel=channel)  # noqa: E731
    return LineOutageResult(
        timestamp=at(t),
        app=AppIdentity(name="line-outage", uuid="o-1"),
        parameters={"window_s": 0.2},
        result=LineOutageBody(
            changes=[LineOutageChange(kind="disconnect", currents=[current(c) for c in tripped])] if tripped else [],
            disconnected=[current(c) for c in out],
            status="Alert" if out else "OK",
        ),
    )


def estimate(t: float, frequency: float) -> ModeEstimationResult:
    mode = ModeEstimate(
        frequency_hz=frequency, damping=0.05, eigenvalue_real=None, eigenvalue_imag=None, electromechanical=True,
        amplitude=0.01, forcing=None, shape_magnitude=[], shape_angle_deg=[],
    )  # fmt: skip
    body = ModeEstimationBody(header_id=HEADER.header_id, channels=[], modes=[mode], status="OK")
    return ModeEstimationResult(timestamp=at(t), app=AppIdentity(name="n4sid", uuid="n-1"), parameters={}, result=body)


@pytest.fixture
def recorded(tmp_path, monkeypatch):
    """What the grid monitor's recorders would hold after 20 s: s2 islanded at 10 s, a line out at
    12 s, and a mode's estimates; frames throughout. Read by the app without its lifespan."""
    folder = tmp_path / "recordings"  # RESULTS_DIR (conftest)
    monkeypatch.setenv("GRID_MONITOR_SOURCES", WITH_FRAMES)
    monkeypatch.setenv("GRID_MONITOR_PAST_FRAMES", "frames")
    monkeypatch.setenv("FRAMES_DIR", str(folder))
    frames = Recorder("frames", dir=folder)
    for k in range(20 * 50):
        t = k / 50
        values = [v for s in range(3) for v in (50.0, 400.0 + s, 10.0 * s + t)]
        frames.run(PmuFrame(timestamp=at(t), mRID="t", header=HEADER, values=values))
    frames.flush()
    results = Recorder("results", dir=folder, messages=RESULT_TOPICS)
    for t in range(20):
        results.run(islanding(t, [["s2"]] if t >= 10 else []))
        results.run(outage(t, ["I_Alpha-Beta"] if t == 12 else [], ["I_Alpha-Beta"] if t >= 12 else []))
        results.run(estimate(t, 0.5 + t / 100))
    results.flush()

    from fastapi.testclient import TestClient

    import server as server_module

    return TestClient(server_module.app)


def past(client, panel: str, moment: datetime):
    return client.get(f"/api/{panel}/past", params={"at": iso(moment)})


def test_the_islanding_assessment_is_the_one_in_force_then(recorded):
    before = past(recorded, "islanding", at(5.5)).json()["islanding"]
    assert [i["stations"] for i in before["islands"]] == [STATIONS]
    after = past(recorded, "islanding", at(15.5)).json()["islanding"]
    assert [i["stations"] for i in after["islands"]] == [["s0", "s1"], ["s2"]]
    assert after["t"] == at(15).timestamp()
    assert past(recorded, "islanding", at(-3600)).json() == {"islanding": None}


def test_the_outage_log_is_what_was_out_then_and_how_it_got_there(recorded):
    before = past(recorded, "line-outage", at(11.5)).json()
    assert before["disconnected"] == [] and before["events"] == []
    after = past(recorded, "line-outage", at(15.5)).json()
    assert after["disconnected"] == ["Alpha-Beta"]
    assert [(e["kind"], e["branches"], e["t"]) for e in after["events"]] == [("disconnect", ["Alpha-Beta"], at(12).timestamp())]


def test_the_oscillation_estimates_are_those_up_to_then(recorded):
    state = past(recorded, "oscillations", at(5.5)).json()
    assert state["estimates"]["t"] == [at(t).timestamp() for t in range(6)]
    assert state["estimates"]["frequency_hz"][-1] == 0.55


def test_the_phasors_are_the_frame_then_coloured_by_the_islands_then(recorded):
    snapshot = past(recorded, "phasors", at(15.5)).json()
    assert snapshot["t"] == pytest.approx(at(15.5).timestamp())
    by_station = {p["station"]: p for p in snapshot["phasors"]}
    assert by_station["s1"]["mag"] == 401_000.0  # kV, sent in volts
    assert by_station["s2"]["ang"] == pytest.approx(math.radians(20 + 15.5), abs=1e-6)  # degrees, sent in radians
    assert {s: p["island"] for s, p in by_station.items()} == {"s0": 0, "s1": 0, "s2": 1}


def test_the_outage_events_of_a_span_are_every_one_in_it(recorded):
    params = {"start": iso(at(0)), "end": iso(at(20))}
    events = recorded.get("/api/line-outage/events", params=params).json()["events"]
    assert [(e["kind"], e["branches"], e["t"]) for e in events] == [("disconnect", ["Alpha-Beta"], at(12).timestamp())]
    params = {"start": iso(at(13)), "end": iso(at(20))}
    assert recorded.get("/api/line-outage/events", params=params).json() == {"events": []}
    backwards = {"start": iso(at(20)), "end": iso(at(0))}
    assert recorded.get("/api/line-outage/events", params=backwards).status_code == 422
    too_long = {"start": iso(at(0)), "end": iso(at(2 * 86400))}
    assert recorded.get("/api/line-outage/events", params=too_long).status_code == 422


def test_what_is_not_recorded_is_a_404_and_a_time_without_a_zone_a_422(recorded, monkeypatch):
    assert past(recorded, "phasors", at(-3600)).status_code == 404  # no frame then
    assert recorded.get("/api/islanding/past", params={"at": "2026-03-14T13:05:05"}).status_code == 422
    monkeypatch.delenv("GRID_MONITOR_SOURCES")
    reply = past(recorded, "phasors", at(15.5))
    assert reply.status_code == 404 and "frames" in reply.json()["detail"]
