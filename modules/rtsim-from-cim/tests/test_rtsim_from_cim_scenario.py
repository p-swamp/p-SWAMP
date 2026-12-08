"""A scenario: events at set times, as TOPS lists them, sent to the engine to apply on time, applied to
``LiveTops``'s shadow and announced once the engine's clock has passed them; sent again to a model built
again, and started over by a reset, which a scenario that loops does itself."""

from __future__ import annotations

from pathlib import Path

import pytest

from pswamp_core.cim import SAMPLE_GRID, CimSettings, GraphVersion, connect_reader, open_store
from pswamp_models.rtsim import ResetSimulationCommand, SimEvent
from pswamp_modules.rtsim_from_cim import RtsimFromCimSource
from pswamp_modules.rtsim_from_cim.follow import Controller
from pswamp_modules.rtsim_from_cim.runner import restart
from pswamp_modules.rtsim_from_cim.scenario import Scenario, read_scenario

SETTINGS = CimSettings(cim_path=SAMPLE_GRID)
ALPHA_BETA = "3f5e0000-0000-4000-8000-000000000024"
LINE = "Alpha-Beta 400 kV line"
HEADER = ["t", "category", "model", "unit", "action", "kwargs"]
SCENARIO = [
    HEADER,
    [5.0, "loads", "Load", "Gamma load LC", "set_power", {"P": 900.0}],
    [2.0, "lines", "Line", LINE, "disconnect", None],
    [2.1, "lines", "Line", LINE, "connect", None],
]


@pytest.fixture(scope="module")
def repo():
    return connect_reader(SETTINGS)


def scenario_file(tmp_path, events, loop=None) -> Scenario:
    path = tmp_path / "scenario.py"
    path.write_text(f"EVENTS = {events!r}\n" + (f"LOOP = {loop!r}\n" if loop is not None else ""), encoding="utf-8")
    return read_scenario(path)


def controller_of(repo, scenario: Scenario) -> Controller:
    controller = Controller(repo, GraphVersion(open_store(SETTINGS)), dt=0.01, scenario=scenario)
    controller.sent = []
    controller.attach(controller.sent.append)
    return controller


def at(controller, t: float) -> None:
    """What the engine sends after a frame: its state at ``t`` on the build's clock."""
    runner = controller.runner
    controller.receive(("state", runner.build, runner.frame + 1, t, runner.sol.y, runner.sol.v, []))


def timed(controller) -> list[tuple]:
    return [(message[1], message[2][0][1][3]) for message in controller.sent if message[0] == "at"]


def connected(controller) -> bool:
    lines = controller.runner.ps.lines["Line"]
    return bool(lines.connected[list(lines.par["name"]).index(LINE)])


def test_a_file_lists_the_events_in_time_order_with_their_arguments(tmp_path):
    events = scenario_file(tmp_path, SCENARIO).events
    assert [(t, action) for t, *_, action, _ in events] == [(2.0, "disconnect"), (2.1, "connect"), (5.0, "set_power")]
    assert events[2][5] == {"P": 900.0} and events[0][5] == {}


def test_kwargs_are_optional(tmp_path):
    scenario = scenario_file(tmp_path, [HEADER[:5], [1.0, "lines", "Line", LINE, "disconnect"]])
    assert scenario.loop is None
    assert scenario.events == [(1.0, "lines", "Line", LINE, "disconnect", {})]


def test_a_file_without_events_is_refused(tmp_path):
    path = tmp_path / "scenario.py"
    path.write_text("SOMETHING = 1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="has no EVENTS"):
        read_scenario(path)


def test_the_engine_is_sent_every_event_at_the_first_look_to_apply_on_its_clock(repo, tmp_path):
    controller = controller_of(repo, scenario_file(tmp_path, SCENARIO))
    assert timed(controller) == []  # no engine reads the link yet
    controller.reports()
    assert timed(controller) == [(2.0, "disconnect"), (2.1, "connect"), (5.0, "set_power")]
    assert not [message for message in controller.sent if message[0] == "event"]


def test_an_event_is_applied_to_the_shadow_and_announced_once_the_engine_passed_it(repo, tmp_path):
    controller = controller_of(repo, scenario_file(tmp_path, SCENARIO))
    at(controller, 1.98)
    assert controller.reports() == [] and connected(controller)

    at(controller, 2.0)
    (said,) = controller.reports()
    assert isinstance(said, SimEvent)
    assert (said.kind, said.mRID, said.cause, said.sim_time) == ("trip", ALPHA_BETA, "scenario", 2.0)
    assert not connected(controller)
    assert not [message for message in controller.sent if message[0] == "event"]  # the engine had it already

    at(controller, 6.0)
    assert [said.kind for said in controller.reports()] == ["reconnect", "load_step"]
    assert connected(controller)
    assert controller.reports() == []


@pytest.mark.parametrize(
    ("event", "complaint"),
    [
        ([1.0, "lines", "Line", "No such line", "disconnect", None], "No such line"),
        ([1.0, "switches", "Switch", "Beta bus coupler", "open", None], "a scenario does"),
        ([1.0, "loads", "Load", "Gamma load LC", "set_power", {"watts": 1}], "watts"),
        ([-1.0, "lines", "Line", LINE, "disconnect", None], "before the start"),
    ],
)
def test_an_event_that_cannot_be_applied_fails_the_start(repo, tmp_path, event, complaint):
    with pytest.raises(ValueError, match=complaint):
        controller_of(repo, scenario_file(tmp_path, [HEADER, event]))


def test_a_reset_starts_the_scenario_over_from_the_reset(repo, tmp_path):
    controller = controller_of(repo, scenario_file(tmp_path, SCENARIO))
    at(controller, 3.0)
    controller.reports()
    controller.sent.clear()

    controller.command(ResetSimulationCommand(request_id="r1"))
    assert controller.runner.build == 1
    # On the new build's clock, which starts at the reset: each event as long after it as after the start.
    assert [action for _, action in timed(controller)] == ["disconnect", "connect", "set_power"]
    assert [t for t, _ in timed(controller)] == pytest.approx([2.0, 2.1, 5.0])
    controller.reports()
    assert len(timed(controller)) == 3  # not sent again

    at(controller, 2.0)
    (said,) = controller.reports()
    assert (said.kind, said.sim_time) == ("trip", pytest.approx(5.0))


def test_a_model_built_again_is_sent_what_is_still_to_come(repo, tmp_path):
    controller = controller_of(repo, scenario_file(tmp_path, SCENARIO))
    at(controller, 2.0)
    controller.reports()
    controller.sent.clear()

    restart(controller.live, controller.runner, "a change it cannot absorb")  # as the graph has it: at t = 2
    assert controller.runner.build == 1
    controller.reports()
    # The rest of the scenario, on its own times: the new build's clock starts at 2 s.
    assert timed(controller) == [(pytest.approx(0.1), "connect"), (3.0, "set_power")]


def test_the_source_reads_the_file_its_events_setting_names(tmp_path):
    path = tmp_path / "scenario.py"
    path.write_text(f"EVENTS = {SCENARIO!r}\n", encoding="utf-8")
    assert [event[0] for event in RtsimFromCimSource(events=str(path)).scenario.events] == [2.0, 2.1, 5.0]
    assert RtsimFromCimSource().scenario == Scenario()


def test_the_example_scenario_applies_to_the_sample_grid(repo):
    example = Path(__file__).parents[1] / "examples" / "scenario_sample_grid.py"
    controller = controller_of(repo, read_scenario(example))
    controller.reports()
    assert len(timed(controller)) == 5


# -- a scenario that loops ---------------------------------------------------------------------


def test_loop_is_read_beside_the_events(tmp_path):
    assert scenario_file(tmp_path, SCENARIO, loop=10).loop == 10.0


@pytest.mark.parametrize(("loop", "complaint"), [(5.0, "after the last event"), (0, "more than 0"), ("10", "a number")])
def test_a_loop_that_is_no_time_after_every_event_is_refused(tmp_path, loop, complaint):
    with pytest.raises(ValueError, match=complaint):
        scenario_file(tmp_path, SCENARIO, loop=loop)


def test_a_scenario_that_loops_resets_the_simulation_and_starts_over(repo, tmp_path):
    controller = controller_of(repo, scenario_file(tmp_path, SCENARIO, loop=10.0))
    at(controller, 9.98)
    assert [said.kind for said in controller.reports()] == ["trip", "reconnect", "load_step"]
    controller.sent.clear()

    at(controller, 10.0)
    said = controller.reports()
    assert [(s.kind, s.cause) for s in said if isinstance(s, SimEvent)] == [("reset", "scenario")]
    assert controller.runner.build == 1
    # The new round, on the new build's clock, which starts at the reset.
    assert [action for _, action in timed(controller)] == ["disconnect", "connect", "set_power"]
    assert connected(controller)  # built again from the graph: the line is in

    at(controller, 2.0)
    (trip,) = controller.reports()
    assert (trip.kind, trip.sim_time) == ("trip", pytest.approx(12.0))
    at(controller, 10.0)
    assert [s.kind for s in controller.reports()] == ["reconnect", "load_step", "reset"]
    assert controller.runner.build == 2


def test_a_reset_by_command_starts_the_loop_over_too(repo, tmp_path):
    controller = controller_of(repo, scenario_file(tmp_path, SCENARIO, loop=10.0))
    at(controller, 4.0)
    controller.reports()
    controller.command(ResetSimulationCommand(request_id="r1"))  # at 4 s: the next loop is 10 s on
    at(controller, 9.0)
    assert "reset" not in [s.kind for s in controller.reports()]
    at(controller, 10.0)
    assert [s.kind for s in controller.reports()][-1] == "reset"
