"""Random load variations (``loads.NoisyLoads``), a driver of the engine: the loads wander around their
set-points once a second of the simulation, each zone's together, a load step moves the set-point, a
model built again starts at its load flow, and the governors hold the frequency. Over TOPS's two-area
model (k2a: governors on every machine); the zones and the settings over the sample grid."""

from __future__ import annotations

import numpy as np
import pytest
from tops.ps_models import k2a

from pswamp_core.cim import SAMPLE_GRID, CimSettings, connect_reader
from pswamp_modules.rtsim_from_cim.engine import SimEngine
from pswamp_modules.rtsim_from_cim.loads import (
    NO_ZONE,
    LoadNoiseSettings,
    NoisyLoads,
    load_zones,
    parse_component,
)
from pswamp_modules.rtsim_from_cim.process import _say_noise
from pswamp_modules.rtsim_from_cim.source import RtsimFromCimSource

IDS = {"loads": {"L1": "mrid-L1", "L2": "mrid-L2"}}
#: Livelier than the defaults, so that a minute shows them.
LIVELY = LoadNoiseSettings(enabled=True, zone=(30.0, 0.02), slow=(30.0, 0.01), fast=(2.0, 0.005), seed=0)


def two_areas(governors: bool = True) -> dict:
    """k2a, with a PLL on every bus as the export has, and its governors or none."""
    model = k2a.load()
    model["pll"] = {"PLL1": [["name", "T_filter", "bus"]] + [[bus[0], 0.1, bus[0]] for bus in model["buses"][1:]]}
    if not governors:
        model.pop("gov")
    return model


def run(settings: LoadNoiseSettings = LIVELY, seconds: float = 60.0, *, zones=None, governors=True):
    """An engine over k2a with its loads wandering, stepped ``seconds`` a frame (0.02 s) at a time:
    the engine, its driver, and each frame's mean frequency and loads' power."""
    noisy = NoisyLoads(settings, zones or {}, IDS)
    engine = SimEngine(two_areas(governors), dt=0.01, drivers=[noisy])
    f, loads = [], []
    for _ in range(round(seconds / 0.02)):
        snapshot = engine.step(2)
        f.append(float(np.mean(snapshot.f_hz)))
        loads.append(snapshot.load_p_mw.copy())
    return engine, noisy, np.array(f), np.array(loads)


def test_the_loads_wander_and_the_governors_hold_the_frequency():
    engine, noisy, f, loads = run()
    assert engine.governed
    assert noisy.names == ["L1", "L2"]
    p0 = np.array([967.0, 1767.0])
    deviation = loads / p0 - 1
    assert np.abs(deviation).max() > 0.005  # they wander...
    assert np.abs(deviation).max() < 0.1  # ...around their set-points
    assert np.ptp(f) > 1e-4 and np.abs(f - 50.0).max() < 0.2


def test_without_governors_it_says_nothing_brings_the_frequency_back():
    engine = SimEngine(two_areas(governors=False), dt=0.01, drivers=[NoisyLoads(LIVELY, {}, IDS)])
    said = []

    class Up:
        send = staticmethod(said.append)

    _say_noise(Up, engine.drivers[0], engine)
    assert not engine.governed
    assert said[0] == ("log", "2 loads wander around their set-points, in 1 zones: no zone")
    assert said[1][0] == "warning" and "no machine has a governor" in said[1][1]


def test_the_loads_are_set_once_a_second_of_the_simulation():
    engine = SimEngine(two_areas(), dt=0.01, drivers=[noisy := NoisyLoads(LIVELY, {}, IDS)])
    engine.step(2)
    first = noisy.deviation.copy()
    assert np.abs(first).max() > 0  # set at the first frame
    for _ in range(40):  # up to 0.82 s
        engine.step(2)
    assert np.array_equal(noisy.deviation, first)
    for _ in range(10):  # past 1 s
        engine.step(2)
    assert not np.array_equal(noisy.deviation, first)


def test_a_seed_makes_a_run_repeatable():
    _, _, f1, loads1 = run(seconds=5.0)
    _, _, f2, loads2 = run(seconds=5.0)
    assert np.array_equal(loads1, loads2) and np.array_equal(f1, f2)
    _, _, _, other = run(LoadNoiseSettings(enabled=True, zone=(30.0, 0.02), seed=1), seconds=5.0)
    assert not np.array_equal(loads1, other)


def test_a_zone_s_loads_wander_together():
    still = LoadNoiseSettings(enabled=True, zone=(30.0, 0.02), slow=(30.0, 0.0), fast=(2.0, 0.0), seed=0)
    _, noisy, _, _ = run(still, 3.0, zones={"mrid-L1": "NO1 SLA", "mrid-L2": "NO1 SLA"})
    assert noisy.zone_names == ["NO1 SLA"]
    assert noisy.deviation[0] == noisy.deviation[1] != 0
    _, noisy, _, _ = run(still, 3.0, zones={"mrid-L1": "NO1 SLA"})
    assert noisy.zone_names == [NO_ZONE, "NO1 SLA"]
    assert noisy.deviation[0] != noisy.deviation[1]


def test_a_load_step_moves_the_set_point_and_the_load_wanders_around_the_new_one():
    engine = SimEngine(two_areas(), dt=0.01, drivers=[noisy := NoisyLoads(LIVELY, {}, IDS)])
    for _ in range(60):
        engine.step(2)
    e = float(noisy.deviation[0])
    engine.apply(("event", ("loads", "Load", "L1", "set_power", {"P": 1067.0})))
    assert noisy.p0[0] == 1067.0 and noisy.q0[0] == 100.0  # Q left out: kept
    assert engine._ps.loads["Load"].par["P"][0] == pytest.approx(1067.0 * (1 + e))
    for _ in range(100):
        engine.step(2)
    assert engine._ps.loads["Load"].par["P"][0] == pytest.approx(1067.0 * (1 + noisy.deviation[0]))


def test_a_model_built_again_starts_at_its_load_flow():
    engine, noisy, _, _ = run(seconds=3.0)
    assert np.abs(noisy.deviation).max() > 0
    engine.rebuild(two_areas())
    assert np.array_equal(noisy.deviation, [0.0, 0.0]) and list(noisy.p0) == [967.0, 1767.0]
    after = engine.step(2)  # the first setting is one second of the noise from 0: close to the set-points
    assert np.allclose(after.load_p_mw, [967.0, 1767.0], rtol=0.02)
    assert np.abs(after.f_hz - 50.0).max() < 0.01


def test_off_by_default_and_set_by_its_settings():
    assert RtsimFromCimSource().load_noise == LoadNoiseSettings()
    source = RtsimFromCimSource(
        load_noise="on", load_noise_zone="300:0.02", load_noise_fast="5:0.001", load_noise_every=0.5, load_noise_seed=7
    )
    assert source.load_noise == LoadNoiseSettings(
        enabled=True, zone=(300.0, 0.02), fast=(5.0, 0.001), every=0.5, seed=7
    )
    with pytest.raises(ValueError, match="LOAD_NOISE is on or off"):
        RtsimFromCimSource(load_noise="yes")
    with pytest.raises(ValueError, match="LOAD_NOISE_SLOW is tau:sigma"):
        RtsimFromCimSource(load_noise_slow="600")
    with pytest.raises(ValueError, match="tau > 0"):
        RtsimFromCimSource(load_noise_fast="0:0.01")
    with pytest.raises(ValueError, match="period"):
        RtsimFromCimSource(load_noise_every=0)
    assert parse_component("X", " 10 : 0.003 ") == (10.0, 0.003)


def test_the_zones_are_the_graph_s_sub_load_areas():
    assert load_zones(connect_reader(CimSettings(cim_path=SAMPLE_GRID))) == {}  # the sample grid has none


async def test_the_source_s_scans_show_the_loads_wander_and_it_warns_with_no_governor(caplog):
    """End to end, over the sample grid (no governor): the engine's process drives the loads, the SCADA
    scans read them, and the log says the frequency will drift."""
    import asyncio

    from pswamp_models.scada import ScadaScan
    from pswamp_modules.rtsim_from_cim.pmu import read_measurements

    settings = CimSettings(cim_path=SAMPLE_GRID)
    loads_p = {
        m.mrid
        for m in read_measurements(connect_reader(settings))
        if m.source == "SCADA" and m.quantity == "P" and m.equipment_class in ("EnergyConsumer", "ConformLoad", "NonConformLoad")
    }
    assert loads_p
    source = RtsimFromCimSource(
        graph=settings, scada_period=1.0, load_noise="on", load_noise_fast="2:0.05", load_noise_every=0.5, load_noise_seed=0
    )
    scans: list[ScadaScan] = []

    async def read() -> None:
        async for record in source.aread():
            if isinstance(record, ScadaScan):
                scans.append(record)
                if len(scans) == 3:
                    return

    with caplog.at_level("INFO", logger="pswamp_modules.rtsim_from_cim"):
        await asyncio.wait_for(read(), 90)
    values = [{a.mRID: a.value for a in scan.analogs} for scan in scans]
    # steady, a load's power is the same in every scan to a micro-watt; wandering, it is not
    assert all(np.ptp([v[mrid] for v in values]) > 0.01 for mrid in loads_p)
    assert "loads wander around their set-points" in caplog.text
    assert "no machine has a governor" in caplog.text
