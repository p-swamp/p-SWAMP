"""The live simulation offline: the frames and scans the source publishes, as fast as they compute."""

from __future__ import annotations

import pytest

from pswamp_core.cim import measurement_table, open_grid
from pswamp_models.pmu import PmuFrame
from pswamp_models.scada import ScadaScan
from pswamp_modules.rtsim_from_cim import LoadNoiseSettings, OfflineSim
from pswamp_modules.rtsim_from_cim.source import STREAM_ID

LINE = "Alpha-Gamma 400 kV line"


@pytest.fixture(scope="module")
def repo():
    found = open_grid("sample")
    if measurement_table(found).empty:
        pytest.skip("the grid has no measurements: the CGMES vocabularies are not available to LazyCIM")
    return found


@pytest.fixture
def sim(repo):
    return OfflineSim(repo, scada_period=1.0)


def frequencies(frame: PmuFrame) -> list[float]:
    return [frame.values[i] for i in frame.header.columns(measurement="f")]


def test_it_yields_the_sources_frames_and_scans_in_time_order(sim):
    messages = list(sim.run(2.0))
    frames = [m for m in messages if isinstance(m, PmuFrame)]
    scans = [m for m in messages if isinstance(m, ScadaScan)]
    assert len(frames) == 100  # 2 s at 50 frames/s
    assert [s.sim_time for s in scans] == pytest.approx([0.02, 1.0, 2.0])
    assert isinstance(messages[0], PmuFrame) and isinstance(messages[1], ScadaScan)  # the first scan with the first frame, as live
    assert {f.mRID for f in frames} == {STREAM_ID} and {s.source for s in scans} == {STREAM_ID}
    stamps = [m.timestamp for m in messages]
    assert stamps == sorted(stamps)
    assert sim.time == pytest.approx(2.0)


def test_a_steady_grid_stays_at_nominal_frequency(sim):
    *_, last = (m for m in sim.run(1.0) if isinstance(m, PmuFrame))
    assert frequencies(last) == pytest.approx([50.0] * len(frequencies(last)), abs=1e-3)


def test_a_trip_at_a_time_disturbs_the_grid_from_then_on(sim):
    frames = [m for m in sim.run(3.0, at={1.0: sim.trip(LINE)}) if isinstance(m, PmuFrame)]
    before, after = frames[:49], frames[55:]
    assert all(f == pytest.approx(50.0, abs=1e-3) for frame in before for f in frequencies(frame))
    assert any(abs(f - 50.0) > 1e-3 for frame in after for f in frequencies(frame))


def test_an_event_sent_for_later_is_applied_when_its_time_comes(sim):
    sim.apply([("at", 1.0, sim.trip(LINE))])  # as SimEngine.apply takes it: a fault's clearing is sent so
    frames = [m for m in sim.run(3.0) if isinstance(m, PmuFrame)]
    before, after = frames[:49], frames[55:]
    assert all(f == pytest.approx(50.0, abs=1e-3) for frame in before for f in frequencies(frame))
    assert any(abs(f - 50.0) > 1e-3 for frame in after for f in frequencies(frame))


def test_an_event_timed_past_a_runs_end_is_applied_in_the_next(sim):
    steady = [m for m in sim.run(1.0, at={1.5: sim.trip(LINE)}) if isinstance(m, PmuFrame)]
    assert all(f == pytest.approx(50.0, abs=1e-3) for frame in steady for f in frequencies(frame))
    frames = [m for m in sim.run(2.0) if isinstance(m, PmuFrame)]  # 1.0 to 3.0: the trip at 1.5
    before, after = frames[:24], frames[30:]
    assert all(f == pytest.approx(50.0, abs=1e-3) for frame in before for f in frequencies(frame))
    assert any(abs(f - 50.0) > 1e-3 for frame in after for f in frequencies(frame))


def test_load_noise_moves_a_steady_grid_and_a_seed_repeats_it(repo):
    noise = LoadNoiseSettings(enabled=True, fast=(1.0, 0.05), every=0.1, seed=7)

    def run():
        return [frequencies(m) for m in OfflineSim(repo, scada_period=0, load_noise=noise).run(2.0)]

    first = run()
    assert any(abs(f - 50.0) > 1e-3 for frame in first for f in frame)  # the sample grid has no governors
    assert run() == first
    assert OfflineSim(repo, scada_period=0, load_noise=LoadNoiseSettings()).noisy is None  # not enabled: off


def test_operable_names_every_branch_and_switch_by_name_and_mrid(sim):
    found = sim.operable()
    line = next(o for o in found if o.name == LINE)
    assert line.kind == "Line" and line.mRID
    assert sim.trip(LINE) == sim.trip(line.mRID)  # either one
    assert {o.kind for o in found} >= {"Line", "Switch"}
    with pytest.raises(KeyError, match="operable"):
        sim.trip("no such line")


@pytest.mark.parametrize(
    ("settings", "error"),
    [
        ({"dt": 0.1}, "whole number of steps"),  # 0.2 steps a frame: no time would pass
        ({"rate": 60}, "whole number of steps"),  # 1.67 steps: frames 0.02 s apart, said to be 60/s
        ({"dt": 0.03}, "whole number of steps"),
        ({"dt": 0}, "must be positive"),
        ({"rate": -50}, "must be positive"),
        ({"scada_period": -1.0}, "scada_period"),
    ],
)
def test_settings_the_live_source_refuses_are_refused_before_the_grid_is_read(settings, error):
    with pytest.raises(ValueError, match=error):
        OfflineSim(None, **settings)


def test_a_run_goes_on_from_where_the_last_stopped(sim):
    list(sim.run(1.0))
    frames = [m for m in sim.run(1.0) if isinstance(m, PmuFrame)]
    assert len(frames) == 50 and sim.time == pytest.approx(2.0)
