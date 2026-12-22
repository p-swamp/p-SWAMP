"""The grid monitor's backend: the grid it draws (read from the CIM graph), the follower of the live
grid that every panel reads, and the panels' sockets end to end with the whole server in-process,
over the three-substation sample grid (conftest). The modules are tested beside their code."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from pswamp_core.cim import SAMPLE_GRID, CimSettings, open_store, stage
from pswamp_models.common import AlarmAction, AlarmEvent, AppIdentity
from pswamp_models.islanding_detection import IslandGroup, IslandingDetectionBody, IslandingDetectionResult
from pswamp_models.line_outage import LineOutageBody, LineOutageChange, LineOutageResult, MeasuredCurrent
from pswamp_models.mode_bank import BankMode, ModeBankBody, ModeBankResult
from pswamp_models.n4sid import ModeChannel, ModeEstimate, ModeEstimationBody, ModeEstimationResult
from pswamp_models.pmu import PmuFrame, PmuHeader

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
SETTINGS = CimSettings(cim_path=SAMPLE_GRID)
STATIONS = {"Alpha_400", "Beta_400", "Gamma_400", "Gamma_132"}
BRANCHES = {"Alpha-Beta_400_kV_line", "Alpha-Gamma_400_kV_line", "Beta-Gamma_400_kV_line", "Gamma_400/132"}

needs_profiles = pytest.mark.skipif(not stage(SETTINGS).writable, reason="the CGMES vocabularies are not available to LazyCIM")


# --- the grid ---------------------------------------------------------------


def test_the_grid_is_a_bus_per_voltage_level_and_its_branches():
    from grid_monitor.topology import read_topology

    topology = read_topology()
    model = topology.model
    assert {bus.name for bus in model.buses} == STATIONS  # the live stream's station names
    assert {bus.name: bus.v_nom for bus in model.buses}["Gamma_132"] == 132
    assert {branch.name for branch in model.branches} == BRANCHES
    assert {branch.name: branch.kind for branch in model.branches}["Gamma_400/132"] == "trafo"
    diagram = model.diagram
    assert set(diagram.buses) == STATIONS and set(diagram.branches) == BRANCHES
    for branch in model.branches:  # every route runs from its from-bus to its to-bus
        path = diagram.branches[branch.name]
        assert tuple(path[0]) == tuple(diagram.buses[branch.from_bus])
        assert tuple(path[-1]) == tuple(diagram.buses[branch.to_bus])
    # Two voltage levels of one substation are drawn apart, but close.
    gamma400, gamma132 = np.array(diagram.buses["Gamma_400"]), np.array(diagram.buses["Gamma_132"])
    assert 0 < np.linalg.norm(gamma400 - gamma132) < 0.1
    # The sample grid is in southern Norway, inside the Nordic outlines.
    assert diagram.countries and diagram.outlines
    # Every line end's current (two per line, three lines; a magnitude and an angle each) finds its branch.
    assert sorted(topology.branch_of_analog.values()) == sorted(4 * sorted(BRANCHES - {"Gamma_400/132"}))


# --- the follower -----------------------------------------------------------


def header(stations: list[str]) -> PmuHeader:
    return PmuHeader(
        station=stations, channel=["f"] * len(stations), measurement=["f"] * len(stations),
        units=["Hz"] * len(stations), data_rate=50.0,
    )  # fmt: skip


def fill(grid, frequencies: list[float | None], seconds: float = 2.0) -> None:
    h = header([f"s{i}" for i in range(len(frequencies))])
    for k in range(int(seconds * 50)):
        grid.window.append(PmuFrame(mRID="t", timestamp=T0 + timedelta(seconds=k / 50), header=h, values=frequencies))


APP = AppIdentity(name="islanding-detection", uuid="app-1")
OUTAGE_APP = AppIdentity(name="line-outage", uuid="app-2")


def islanding(
    islands: list[tuple[list[str], float]], unassigned: list[str], *, stations: int, main_mean_freq: float = 50.0
) -> IslandingDetectionResult:
    """An assessment made on the layout ``fill`` writes for ``stations`` stations."""
    return IslandingDetectionResult(
        timestamp=T0,
        app=APP,
        parameters={"window_length_s": 10.0, "mean_threshold": 0.05, "eval_freq": 1.0},
        result=IslandingDetectionBody(
            header_id=header([f"s{i}" for i in range(stations)]).header_id,
            islands=[IslandGroup(stations=group, mean_freq=f) for group, f in islands],
            main_mean_freq=main_mean_freq,
            unassigned=unassigned,
            status="Emergency" if islands else "OK",
        ),
    )


def outage(changes: list[tuple[str, list[str]]], disconnected: list[str]) -> LineOutageResult:
    current = lambda channel: MeasuredCurrent(station="s0", channel=channel)  # noqa: E731
    return LineOutageResult(
        timestamp=T0,
        app=OUTAGE_APP,
        parameters={"window_s": 0.2},
        result=LineOutageBody(
            changes=[LineOutageChange(kind=kind, currents=[current(c) for c in channels]) for kind, channels in changes],
            disconnected=[current(c) for c in disconnected],
            status="Alert" if disconnected else "OK",
        ),
    )


def test_the_main_system_is_every_station_in_no_island_that_the_module_assessed():
    from grid_monitor.live import GridFeed

    grid = GridFeed()
    # s3 had no lock (0 Hz) and s4 a gap: the module left both out, though the server's window
    # holds a value for each, so they are in no group here either, nor in the main system's mean.
    fill(grid, [50.0, 50.0, 50.2, 0.0, 50.0])
    grid.handle(islanding([(["s2"], 50.2)], ["s3", "s4"], stations=5, main_mean_freq=50.01))
    islands = grid.islanding.islands
    assert [(i.index, i.stations) for i in islands] == [(0, ["s0", "s1"]), (1, ["s2"])]
    assert islands[0].mean_freq == pytest.approx(50.01) and islands[1].mean_freq == pytest.approx(50.2)
    assert grid.island_of == {"s0": 0, "s1": 0, "s2": 1}
    assert grid.islanding.status == "Emergency" and grid.islanding.parameters.window_length == 10.0
    assert [(s.app_name, s.status) for s in grid.statuses()] == [("islanding-detection", "Emergency")]


def test_a_mode_estimate_is_the_n4sid_module_s_status():
    from grid_monitor.live import GridFeed

    grid = GridFeed()
    body = ModeEstimationBody(header_id="h", channels=[], modes=[], status="Emergency")
    grid.handle(ModeEstimationResult(timestamp=T0, app=AppIdentity(name="n4sid", uuid="n-1"), parameters={}, result=body))
    assert [(s.app_name, s.status) for s in grid.statuses()] == [("n4sid", "Emergency")]


def test_the_mode_bank_s_result_is_its_status_and_a_new_instance_clears_its_alarms():
    from grid_monitor.live import GridFeed

    def bank(uuid: str, status: str) -> ModeBankResult:
        body = ModeBankBody(header_id="h", channels=[], modes=[], events=[], status=status)
        return ModeBankResult(timestamp=T0, app=AppIdentity(name="mode-bank", uuid=uuid), parameters={}, result=body)

    grid = GridFeed()
    grid.handle(AlarmEvent(timestamp=T0, alarm_uuid="a1", app=AppIdentity(name="mode-bank", uuid="b-1"),
                           type="init", status="Alert", message="Mode 0 at 0.69 Hz: excited, Alert."))  # fmt: skip
    grid.handle(bank("b-1", "Alert"))
    assert [(s.app_name, s.status) for s in grid.statuses()] == [("mode-bank", "Alert")]
    # A new instance (its run started over) replaces the row, and clears the alarm the old one left open.
    grid.handle(bank("b-2", "OK"))
    assert [(s.app_name, s.status) for s in grid.statuses()] == [("mode-bank", "OK")]
    assert [a.status for a in grid.alarms.list()] == ["not_critical"]


def test_a_status_row_and_an_alarm_name_the_dashboard_of_the_module_s_results():
    from grid_monitor.live import GridFeed

    def bank(uuid: str) -> ModeBankResult:
        body = ModeBankBody(header_id="h", channels=[], modes=[], events=[], status="Alert")
        return ModeBankResult(timestamp=T0, app=AppIdentity(name="mode-bank", uuid=uuid), parameters={}, result=body)

    grid = GridFeed()
    # The bank publishes a frame's alarms before its body; the pipeline file already says what it publishes.
    grid.handle(AlarmEvent(timestamp=T0, alarm_uuid="a1", app=AppIdentity(name="mode-bank", uuid="b-1"),
                           type="init", status="Alert", message="Mode 0 at 0.69 Hz: excited, Alert."))  # fmt: skip
    assert [a.dashboard for a in grid.alarm_list()] == ["oscillations"]
    grid.handle(bank("b-1"))
    assert [a.dashboard for a in grid.alarm_list()] == ["oscillations"]
    grid.handle(outage([], []))
    grid.handle(islanding([], [], stations=0))
    grid.handle(estimate(0.0, []))
    dashboards = {s.app_name: s.dashboard for s in grid.statuses()}
    assert dashboards == {"islanding-detection": "islanding", "line-outage": "line-outage",
                          "mode-bank": "oscillations", "n4sid": "oscillations"}  # fmt: skip


def test_a_module_the_grid_monitor_has_no_dashboard_for_has_none():
    from typing import Literal

    from pydantic import BaseModel

    from grid_monitor.live import GridFeed
    from pswamp_models.common import AppStatus, ResultEnvelope

    class WithStatus(BaseModel):
        status: AppStatus

    class WithStatusResult(ResultEnvelope[WithStatus]):
        version: Literal["v1"] = "v1"

    grid = GridFeed()
    app = AppIdentity(name="my-module", uuid="app-3")
    grid.handle(WithStatusResult(timestamp=T0, app=app, result=WithStatus(status="Alert")))
    grid.handle(AlarmEvent(timestamp=T0, alarm_uuid="a1", app=app, type="init", status="Alert", message="!"))
    assert [s.dashboard for s in grid.statuses()] == [None]
    assert [a.dashboard for a in grid.alarm_list()] == [None]


def test_an_alarm_keeps_what_its_init_says_it_is_about():
    from grid_monitor.live import GridFeed

    grid = GridFeed()
    app = AppIdentity(name="mode-bank", uuid="b-1")
    init = AlarmEvent(timestamp=T0, alarm_uuid="a1", app=app, type="init", status="Alert", message="Mode 3: excited.",
                      subject={"mode_id": 3})  # fmt: skip
    grid.handle(AlarmEvent.model_validate_json(init.model_dump_json()))  # as it crosses the transport
    seen = AlarmAction(timestamp=T0, alarm_uuid="a1", type="acknowledge", message="Seen.", client_id="1")
    assert grid.alarms.act(seen)  # an operator's action names no subject
    grid.handle(init.model_copy(update={"type": "not_critical", "status": "OK", "subject": None}))
    grid.handle(ModeBankResult(timestamp=T0, app=app.model_copy(update={"uuid": "b-2"}), parameters={},
                               result=ModeBankBody(header_id="h", channels=[], modes=[], events=[], status="OK")))  # fmt: skip
    [alarm] = grid.alarm_list()
    assert alarm.subject == {"mode_id": 3} and isinstance(alarm.subject["mode_id"], int)
    assert '"subject":{"mode_id":3}' in alarm.model_dump_json()


def estimate(t: float, modes: list[tuple[float | None, float | None, bool]], header_id: str = "h") -> ModeEstimationResult:
    """One N4SID window ending ``t`` s after T0, each mode (frequency, damping, electromechanical)."""
    rows = [
        ModeEstimate(frequency_hz=f, damping=d, eigenvalue_real=None, eigenvalue_imag=None, electromechanical=em,
                     amplitude=0.01, forcing=None, shape_magnitude=[], shape_angle_deg=[])
        for f, d, em in modes
    ]  # fmt: skip
    body = ModeEstimationBody(header_id=header_id, channels=[], modes=rows, status="OK")
    app = AppIdentity(name="n4sid", uuid="n-1")
    return ModeEstimationResult(timestamp=T0 + timedelta(seconds=t), app=app, parameters={"window_s": 20.0}, result=body)


def test_the_oscillations_panel_keeps_the_electromechanical_estimates_of_the_bank_s_horizon():
    from grid_monitor.live import GridFeed

    grid = GridFeed()
    assert grid.oscillations.modes == [] and grid.oscillations.estimates.t == []  # a state before anything is heard
    grid.handle(estimate(0.0, [(0.5, 0.04, True), (-0.5, 0.04, True), (5.0, 0.2, False), (0.8, None, True)]))
    assert grid.oscillations.estimates.frequency_hz == [0.5]  # not its conjugate, nor out of band, nor unknown damping
    assert grid.oscillations.window_length == 20.0
    grid.handle(estimate(100.0, [(0.6, 0.02, True)]))
    grid.handle(estimate(121.0, [(0.7, 0.03, True)]))
    assert grid.oscillations.estimates.frequency_hz == [0.6, 0.7]  # the first is older than the 120 s horizon
    grid.handle(estimate(122.0, [(0.9, 0.05, True)], header_id="other"))
    assert grid.oscillations.estimates.frequency_hz == [0.9]  # a new layout starts over


def test_the_oscillations_panel_draws_the_bank_s_modes_over_its_stations():
    from grid_monitor.live import GridFeed

    grid = GridFeed()
    mode = BankMode(
        id=3, frequency_hz=0.61234567, damping=0.021, shape_magnitude=[1.0, None], shape_angle_deg=[0.0, None],
        active=True, tentative=False, first_seen=T0, last_seen=T0 + timedelta(seconds=5), excitation=0.04, level="Emergency",
    )  # fmt: skip
    channels = [ModeChannel(station="Alpha_400", channel="f", used=True), ModeChannel(station="Beta_400", channel="f", used=False)]
    body = ModeBankBody(header_id="h", channels=channels, modes=[mode], events=[], status="Emergency")
    parameters = {"horizon": 60.0, "damping_alert": 0.06, "damping_emergency": 0.02}
    grid.handle(ModeBankResult(timestamp=T0, app=AppIdentity(name="mode-bank", uuid="b-1"), parameters=parameters, result=body))
    state = grid.oscillations
    assert state.status == "Emergency" and state.stations == ["Alpha_400", "Beta_400"]
    assert (state.horizon, state.damping_alert, state.damping_emergency) == (60.0, 0.06, 0.02)
    [drawn] = state.modes
    assert drawn.id == 3 and drawn.frequency_hz == 0.6123 and drawn.level == "Emergency"
    assert drawn.shape_magnitude == [1.0, None] and drawn.last_seen - drawn.first_seen == 5.0


def test_an_assessment_of_another_layout_keeps_the_last_one():
    from grid_monitor.live import GridFeed

    grid = GridFeed()
    fill(grid, [50.0, 50.0])
    grid.handle(islanding([], [], stations=2))
    before = grid.islanding
    grid.handle(islanding([(["s2"], 50.2)], [], stations=3))  # made before the simulation rebuilt
    assert grid.islanding is before


def test_an_instance_s_open_alarms_are_cleared_when_its_module_restarts():
    from grid_monitor.live import GridFeed

    grid = GridFeed()
    alarm = AlarmEvent(timestamp=T0, alarm_uuid="a1", app=APP, type="init", status="Emergency", message="Alarm issued.")
    grid.handle(alarm)
    grid.handle(alarm.model_copy(update={"alarm_uuid": "a0", "type": "not_critical", "status": "OK"}))
    status = lambda: {a.uuid: a.status for a in grid.alarms.list()}  # noqa: E731
    assert status() == {"a1": "unseen", "a0": "not_critical"}
    grid.handle(islanding([], [], stations=0))  # the same instance: nothing changes
    assert status() == {"a1": "unseen", "a0": "not_critical"}
    restarted = islanding([], [], stations=0).model_copy(update={"app": AppIdentity(name=APP.name, uuid="app-1b")})
    grid.handle(restarted)
    assert status() == {"a1": "not_critical", "a0": "not_critical"}
    a1 = next(a for a in grid.alarms.list() if a.uuid == "a1")
    assert a1.events[-1].message == "Alarm cleared: the module was restarted."
    assert len(next(a for a in grid.alarms.list() if a.uuid == "a0").events) == 1  # closed already: untouched


def test_the_outage_log_is_newest_first_and_says_what_is_out_now():
    from grid_monitor.live import GridFeed

    grid = GridFeed()
    grid.handle(outage([], []))
    assert grid.outages.events == [] and grid.outages.disconnected == []
    grid.handle(outage([("disconnect", ["I_L1", "I_L2"])], ["I_L1", "I_L2"]))
    grid.handle(outage([("connect", ["I_L2"])], ["I_L1"]))
    log = grid.outages
    assert [(e.kind, e.branches) for e in log.events] == [("connect", ["L2"]), ("disconnect", ["L1", "L2"])]
    assert log.disconnected == ["L1"]  # named by the channel, with no topology to name it
    assert log.app_name == "line-outage" and log.window_length == 0.2


def test_any_module_whose_result_says_its_status_shows_in_the_status_panel():
    """A module the grid monitor knows nothing else of (one added by --extra-modules, say)."""
    from typing import Literal

    from pydantic import BaseModel

    from grid_monitor.live import GridFeed
    from pswamp_models.common import AppStatus, ResultEnvelope

    class WithStatus(BaseModel):
        status: AppStatus

    class WithStatusResult(ResultEnvelope[WithStatus]):
        version: Literal["v1"] = "v1"

    class Silent(BaseModel):
        value: float

    class SilentResult(ResultEnvelope[Silent]):
        version: Literal["v1"] = "v1"

    grid = GridFeed()
    grid.handle(WithStatusResult(timestamp=T0, app=AppIdentity(name="my-module", uuid="app-3"), result=WithStatus(status="Alert")))
    grid.handle(SilentResult(timestamp=T0, app=AppIdentity(name="silent", uuid="app-4"), result=Silent(value=1.0)))
    grid.handle(outage([], []))
    assert [(s.app_name, s.status) for s in grid.statuses()] == [("line-outage", "OK"), ("my-module", "Alert")]


def test_the_folds_change_nothing_they_are_given():
    """What a replay of stored results folds with: the same as the live grid, with no state of its own."""
    from grid_monitor.folds import Oscillations, fold_bank, fold_estimate, fold_islanding, fold_outages, island_of
    from pswamp_web.wire import LineOutageLog

    h = header(["s0", "s1", "s2"])
    assessment = fold_islanding(h, islanding([(["s2"], 50.2)], [], stations=3))
    assert island_of(assessment) == {"s0": 0, "s1": 0, "s2": 1}
    assert fold_islanding(None, islanding([], [], stations=3)) is None  # no layout to find the main system in

    log = LineOutageLog(events=[])
    folded, changed = fold_outages(log, outage([("disconnect", ["I_L1"])], ["I_L1"]), lambda c: c.channel.removeprefix("I_"))
    assert changed and folded.disconnected == ["L1"] and log.events == [] and log.disconnected == []

    empty = Oscillations()
    first = fold_estimate(empty, estimate(0.0, [(0.5, 0.04, True)]))
    second = fold_estimate(first, estimate(130.0, [(0.6, 0.03, True)]))
    assert empty.estimates == () and empty.state.estimates.t == []
    assert first.state.estimates.frequency_hz == [0.5] and second.state.estimates.frequency_hz == [0.6]
    body = ModeBankBody(header_id="h", channels=[], modes=[], events=[], status="Alert")
    banked = fold_bank(second, ModeBankResult(timestamp=T0, app=AppIdentity(name="mode-bank", uuid="b-1"),
                                              parameters={"horizon": 60.0}, result=body))  # fmt: skip
    assert (banked.state.status, banked.state.horizon) == ("Alert", 60.0) and second.state.status == "OK"
    assert banked.state.estimates == second.state.estimates  # the bank leaves the estimates as they are


def test_a_current_s_branch_is_found_through_its_analog():
    from grid_monitor.live import GridFeed
    from grid_monitor.topology import Topology
    from pswamp_web.wire import GridModel

    grid = GridFeed()
    grid.topology = Topology(model=GridModel(buses=[], branches=[], pmus=[], bbox=(0, 0, 1, 1)), branch_of_analog={"a1": "Line_one"})
    assert grid.branch_of(MeasuredCurrent(station="s", channel="I_Line one", analog="a1")) == "Line_one"
    assert grid.branch_of(MeasuredCurrent(station="s", channel="I_other", analog="unknown")) == "other"


async def test_the_grid_is_read_again_when_the_simulation_rebuilds_its_model(monkeypatch):
    import grid_monitor.live as live

    reads = []
    monkeypatch.setattr(live, "read_topology", lambda: reads.append(len(reads)) or f"grid {len(reads)}")
    grid = live.GridFeed()

    def frame(stations: int) -> PmuFrame:
        return PmuFrame(mRID="t", timestamp=T0, header=header([f"s{i}" for i in range(stations)]), values=[50.0] * stations)

    grid.on_frame(frame(2))  # the first layout: nothing read yet, nothing to read again
    assert await grid.grid() == "grid 1"
    grid.on_frame(frame(2))
    assert await grid.grid() == "grid 1" and len(reads) == 1  # the same layout: read once
    grid.on_frame(frame(3))  # rebuilt
    assert await grid.grid() == "grid 2" and grid.topology == "grid 2"

    # A rebuild during a read: that read may be of the old grid, so it is followed by another.
    grid._topology = None
    pending = grid._read()  # read 3, under way
    grid.on_frame(frame(4))
    await pending
    await asyncio.sleep(0)
    assert await grid.grid() == "grid 4" and grid.topology == "grid 4"


async def test_a_view_wakes_on_what_it_listens_for_and_on_every_nudge():
    from grid_monitor.live import ALARMS, LINE_OUTAGE, GridFeed, Views

    views = Views(reads=lambda _client_id: grid)
    grid = GridFeed(views=views)
    with views.updates("1", ALARMS) as alarms, views.updates("1", LINE_OUTAGE) as outages:
        grid.handle(
            AlarmEvent(timestamp=T0, alarm_uuid="al-1", app=APP, type="init", status="Emergency", message="an island")
        )
        assert (await asyncio.wait_for(alarms.get(), 1)).topic == ALARMS
        assert outages.empty()
        assert [a.status for a in grid.alarms.list()] == ["unseen"]
        grid.nudge()
        assert (await asyncio.wait_for(outages.get(), 1)).topic is None


# --- the panels, end to end --------------------------------------------------


@pytest.fixture
def server(monkeypatch):
    """The whole server, in-memory transport: the grid-monitor pipeline's modules are hosted in-process."""
    monkeypatch.delenv("PSWAMP_TRANSPORT", raising=False)
    monkeypatch.delenv("PSWAMP_CIM_URL", raising=False)
    monkeypatch.delenv("GRID_MONITOR_SOURCES", raising=False)
    from fastapi.testclient import TestClient

    import server as server_module

    with TestClient(server_module.app) as client:
        yield client
    open_store(SETTINGS).reset()


def receive_until(ws, until, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        message = ws.receive_json()
        if until(message):
            return message
    raise AssertionError("no such message in time")


def test_every_panel_shows_the_live_grid(server):
    model = server.get("/api/grid/model").json()
    assert {bus["name"] for bus in model["buses"]} == STATIONS
    catalogue = server.get("/api/time-window/channels").json()["channels"]
    assert {c["station"] for c in catalogue if c["measurement"] == "f"} == STATIONS

    with server.websocket_connect("/api/time-window/ws?client_id=5101") as ws:
        first = ws.receive_json()
        assert first["mode"] == "full" and {c["measurement"] for c in first["channels"]} == {"f"}
        assert first["sampling_rate"] == 50
        assert receive_until(ws, lambda m: m["mode"] == "append")["t"]

    with server.websocket_connect("/api/phasors/ws?client_id=5101") as ws:
        phasors = receive_until(ws, lambda m: all(p["mag"] is not None for p in m["phasors"]))["phasors"]
    by_station = {p["station"]: p for p in phasors}
    assert set(by_station) == STATIONS
    assert 0.95 * 400e3 < by_station["Alpha_400"]["mag"] < 1.05 * 400e3  # volts, from the stream's kV
    assert all(abs(p["ang"]) < np.pi for p in phasors)  # radians, from the stream's degrees

    # The detector publishes nothing until its 10 s window has filled: this takes that long.
    with server.websocket_connect("/api/islanding/ws?client_id=5101") as ws:
        state = receive_until(ws, lambda m: m["islanding"] is not None)
    main = state["islanding"]["islands"][0]
    assert main["index"] == 0 and set(main["stations"]) == STATIONS and 49.5 < main["mean_freq"] < 50.5

    # The bank needs a disturbance to find a mode, but the panel has a state from the start.
    with server.websocket_connect("/api/oscillations/ws?client_id=5101") as ws:
        state = ws.receive_json()
    assert state["type"] == "state" and isinstance(state["modes"], list) and state["damping_emergency"] == 0.03

    with server.websocket_connect("/api/app-status/ws?client_id=5101") as ws:
        # n4sid's 20 s window may not have filled yet, so neither it nor the mode bank may have a row.
        table = receive_until(ws, lambda m: len(m["apps"]) >= 2)
    assert {"islanding-detection", "line-outage"} <= {a["app_name"] for a in table["apps"]} <= {"islanding-detection", "line-outage", "n4sid", "mode-bank"}
    assert table["feed"]["source"] == "rtsim" and table["feed"]["streaming"] and table["feed"]["data_rate"] == 50


@needs_profiles
def test_a_line_taken_out_on_the_graph_is_an_outage_on_its_branch(server):
    deadline = time.monotonic() + 60
    while (answer := server.get("/api/cim-graph/layout")).status_code == 503:  # the grid is loading
        assert time.monotonic() < deadline, "the grid never loaded"
        time.sleep(0.05)
    layout = answer.json()
    line = next(b for b in layout["branches"] if b["name"] == "Beta-Gamma 400 kV line")
    path, body = f"/api/cim-graph/lines/{line['mrid']}?client_id=5102", {"open": True}
    while (answer := server.post(path, json=body)).status_code == 409 and "not running" in answer.json()["detail"]:
        assert time.monotonic() < deadline, "the simulation never started"  # it operates the line (ADR-015)
        time.sleep(0.2)
    assert answer.status_code == 200
    with server.websocket_connect("/api/line-outage/ws?client_id=5102") as ws:
        log = receive_until(ws, lambda m: m["disconnected"])
    assert log["disconnected"] == ["Beta-Gamma_400_kV_line"]  # a GridBranch.name of /api/grid/model
    assert log["events"][0]["kind"] == "disconnect" and log["events"][0]["branches"] == ["Beta-Gamma_400_kV_line"]


def test_an_alarm_s_operator_actions_are_everyone_s(server):
    from grid_monitor.live import LIVE

    LIVE.handle(AlarmEvent(timestamp=T0, alarm_uuid="al-test", app=APP, type="init", status="Emergency", message="test"))
    with (
        server.websocket_connect("/api/islanding/ws?client_id=5103") as mine,
        server.websocket_connect("/api/islanding/ws?client_id=5104") as theirs,
    ):
        mine.receive_json(), theirs.receive_json()
        assert server.post("/api/islanding/alarms/al-test/acknowledge?client_id=5103").status_code == 200
        status = lambda m: next(a["status"] for a in m["alarms"]["alarms"] if a["uuid"] == "al-test")  # noqa: E731
        assert status(receive_until(theirs, lambda m: status(m) == "acknowledged"))  # another client sees it
    assert server.post("/api/islanding/alarms/no-such/silence?client_id=5103").status_code == 404
