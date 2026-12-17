"""The N4SID mode estimation module: frequencies in, the modes of oscillation out."""

import asyncio
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from pswamp_core.host import ModuleHost
from pswamp_core.transport import InMemoryTransport
from pswamp_core.util.tasks import cancel_and_wait
from pswamp_models.n4sid import ModeEstimationResult
from pswamp_models.pmu import PmuFrame, PmuHeader
from pswamp_modules.n4sid import N4SIDModule
from pswamp_modules.n4sid.core import fill_gaps, max_block_rows, max_signals, n4sid

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
RATE = 50.0
DT = 1 / RATE


def ringdown(modes, seconds, n_channels=6, noise=1e-5, seed=0) -> np.ndarray:
    """Frequencies [Hz] of ``n_channels`` stations: 50 Hz plus a ringdown of each ``(freq, damping)``
    mode, each with a mode shape of its own, and a little measurement noise."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(round(seconds * RATE))) * DT
    y = np.full((len(t), n_channels), 50.0)
    for freq, damping in modes:
        omega = 2 * np.pi * freq
        lam = -damping * omega + 1j * omega * np.sqrt(1 - damping**2)
        shape = rng.uniform(0.5, 1.0, n_channels) * np.exp(1j * rng.uniform(-np.pi, np.pi, n_channels))
        y += 0.05 * np.real(np.exp(lam * t)[:, None] * shape[None, :])
    return y + noise * rng.standard_normal(y.shape)


def header(n_channels: int, rate: float = RATE) -> PmuHeader:
    return PmuHeader(
        station=[f"s{i}" for i in range(n_channels)],
        channel=["f"] * n_channels,
        measurement=["f"] * n_channels,
        units=["Hz"] * n_channels,
        data_rate=rate,
        analog=[f"a{i}" for i in range(n_channels)],
    )


def frames(y: np.ndarray, start: float = 0.0) -> list[PmuFrame]:
    h = header(y.shape[1])
    return [
        PmuFrame(
            mRID="test",
            timestamp=T0 + timedelta(seconds=start + k * DT),
            header=h,
            values=[None if np.isnan(v) else float(v) for v in row],
        )
        for k, row in enumerate(y)
    ]


def results(module: N4SIDModule, stream: list[PmuFrame]) -> list[ModeEstimationResult]:
    return [m for frame in stream for m in module.run(frame) if isinstance(m, ModeEstimationResult)]


def em_modes(result: ModeEstimationResult) -> list[tuple[float, float]]:
    """(frequency, damping) of the electromechanical modes, positive frequencies only."""
    return [(m.frequency_hz, m.damping) for m in result.result.modes if m.electromechanical and m.frequency_hz > 0]


# --- the analysis, with plain values ---------------------------------------------------------------


def same_modes(a: dict, b: dict) -> bool:
    """Whether two identifications found the same eigenvalues: not bit for bit, since one call can round
    another way than the next (about 1e-7 here); one block row more or less moves them a thousand times that."""
    return np.allclose(a["eigs"], b["eigs"], rtol=0, atol=1e-4 * np.abs(b["eigs"]).max())


def test_n4sid_finds_the_modes_of_a_ringdown():
    y = ringdown([(0.5, 0.05), (1.2, 0.10)], seconds=20)
    sid = n4sid(y, DT, sys_order=6, num_block_rows=10)
    found = sorted((f, d) for f, d, em in zip(sid["freq"], sid["damping"], sid["em_idx"]) if em and f > 0)
    assert len(found) == 2
    (f1, d1), (f2, d2) = found
    assert f1 == pytest.approx(0.5, abs=0.01) and d1 == pytest.approx(0.05, abs=0.01)
    assert f2 == pytest.approx(1.2, abs=0.01) and d2 == pytest.approx(0.10, abs=0.01)
    # The least damped electromechanical mode comes first.
    assert sid["em_idx"][0] and sid["damping"][0] == pytest.approx(0.05, abs=0.01)
    assert sid["mode_shapes"].shape == (6, 6) and np.all(np.isfinite(sid["forcing"]))


def test_the_offset_of_the_frequencies_takes_no_eigenvalue():
    """The 50 Hz is removed with the means, so order 2 is the one mode, on channels and components alike."""
    y = ringdown([(0.7, 0.05)], seconds=20, n_channels=8)
    for n_components in (None, 3):
        sid = n4sid(y, DT, sys_order=2, num_block_rows=10, n_components=n_components)
        assert abs(sid["freq"][0]) == pytest.approx(0.7, abs=0.01) and sid["em_idx"].all()


def test_n4sid_leaves_out_a_channel_with_missing_data():
    y = ringdown([(0.5, 0.05)], seconds=20)
    y[100, 2] = np.nan
    sid = n4sid(y, DT, sys_order=4, num_block_rows=10)
    assert np.all(np.isnan(sid["mode_shapes"][2])) and np.all(np.isfinite(sid["mode_shapes"][[0, 1, 3, 4, 5]]))


def test_fill_gaps_interpolates_a_short_gap_and_drops_a_long_one():
    t = np.arange(500) * DT
    y = np.column_stack([np.sin(t), np.cos(t)])
    keep = np.ones(500, dtype=bool)
    keep[100:103] = False  # three missing frames: 0.06 s, interpolated
    y[200:220, 1] = np.nan  # 0.4 s missing in one channel: too long
    filled = fill_gaps(t[keep], y[keep], DT, max_gap=0.1)
    assert filled.shape == (500, 2)
    assert np.allclose(filled[100:103, 0], np.sin(t[100:103]), atol=1e-3)  # linear, over 80 ms
    assert np.all(np.isnan(filled[:, 1]))


def test_fill_gaps_lays_out_no_grid_across_an_outage():
    """An archive's outage is days long: a uniform grid over it would be gigabytes, all of it missing."""
    t = np.arange(500) * DT
    t[250:] += 3 * 86400
    filled = fill_gaps(t, np.ones((500, 2)), DT, max_gap=0.1)
    assert filled.shape == (500, 2) and np.all(np.isnan(filled))
    # The longest gap allowed is still filled, and one sample more is not.
    for missing, kept in ((5, True), (6, False)):
        t = np.arange(500) * DT
        t[250:] += missing * DT
        assert np.all(np.isfinite(fill_gaps(t, np.ones((500, 2)), DT, max_gap=0.1))) == kept


def test_n4sid_on_principal_components_finds_the_modes_of_many_channels():
    """60 channels over 20 s: too many for 20 block rows on the channels, enough on 10 components."""
    y = ringdown([(0.5, 0.05), (1.2, 0.10)], seconds=20, n_channels=60)
    with pytest.raises(ValueError, match="too few"):
        n4sid(y, DT, sys_order=6, num_block_rows=20)
    sid = n4sid(y, DT, sys_order=6, num_block_rows=20, n_components=10)
    found = sorted((f, d) for f, d, em in zip(sid["freq"], sid["damping"], sid["em_idx"]) if em and f > 0)
    assert len(found) == 2
    (f1, d1), (f2, d2) = found
    assert f1 == pytest.approx(0.5, abs=0.01) and d1 == pytest.approx(0.05, abs=0.01)
    assert f2 == pytest.approx(1.2, abs=0.01) and d2 == pytest.approx(0.10, abs=0.01)
    assert sid["mode_shapes"].shape == (60, 6) and 0.99 < sid["explained"] <= 1
    assert np.all(np.isfinite(sid["forcing"]))


def test_principal_components_keep_the_channel_mode_shapes_and_units():
    """On components, the mode shapes are per channel and in the channels' units, as without them."""
    y = ringdown([(0.7, 0.05)], seconds=20, n_channels=8)
    on_channels = n4sid(y, DT, sys_order=4, num_block_rows=10)
    on_components = n4sid(y, DT, sys_order=4, num_block_rows=10, n_components=3)
    assert on_channels["explained"] == 1.0
    # The 0.7 Hz mode, positive frequency.
    a, b = (int(np.argmin(abs(sid["freq"] - 0.7))) for sid in (on_channels, on_components))
    assert on_components["freq"][b] == pytest.approx(on_channels["freq"][a], abs=0.005)
    shape_a, shape_b = on_channels["mode_shapes"][:, a], on_components["mode_shapes"][:, b]
    rotation = np.vdot(shape_a, shape_b) / np.vdot(shape_a, shape_a)  # the eigenvectors' arbitrary scale
    assert np.allclose(shape_b, rotation * shape_a, atol=0.02 * np.max(abs(shape_b)))
    # (Not the forcing: in a ringdown it is that of the measurement noise, which the components cut.)
    assert on_components["amplitude"][b] == pytest.approx(on_channels["amplitude"][a], rel=0.02)


def test_auto_takes_the_channels_while_they_fit_the_window_and_components_after():
    assert max_signals(1000, 10) == 49  # 2*10*(49+1)-1 = 999 samples
    y = ringdown([(0.7, 0.05)], seconds=20, n_channels=50)  # 1000 samples
    fits = n4sid(y[:, :49], DT, sys_order=4, num_block_rows=10, n_components="auto")
    assert fits["explained"] == 1.0
    assert same_modes(fits, n4sid(y[:, :49], DT, sys_order=4, num_block_rows=10))
    with pytest.raises(ValueError, match="too few"):
        n4sid(y, DT, sys_order=4, num_block_rows=10)
    over = n4sid(y, DT, sys_order=4, num_block_rows=10, n_components="auto")  # 49 components of 50
    assert over["explained"] < 1.0 and over["mode_shapes"].shape == (50, 4)
    assert abs(over["freq"][0]) == pytest.approx(0.7, abs=0.01)


def test_as_many_components_as_channels_is_the_channels():
    y = ringdown([(0.5, 0.05)], seconds=20)
    y[100, 2] = np.nan
    plain = n4sid(y, DT, sys_order=4, num_block_rows=10)
    same = n4sid(y, DT, sys_order=4, num_block_rows=10, n_components=5)  # 5 usable channels
    assert same_modes(same, plain) and same["explained"] == 1.0


def test_auto_block_rows_are_the_most_that_fit_the_signals_identified_on():
    assert max_block_rows(1000, 10) == 45 and max_signals(1000, 45) >= 10 and max_signals(1000, 46) < 10
    y = ringdown([(0.7, 0.05)], seconds=20, n_channels=10)  # 1000 samples
    auto = n4sid(y, DT, sys_order=4, num_block_rows="auto")
    assert same_modes(auto, n4sid(y, DT, sys_order=4, num_block_rows=45))
    assert not same_modes(auto, n4sid(y, DT, sys_order=4, num_block_rows=44))
    few = n4sid(y[:, :3], DT, sys_order=4, num_block_rows="auto")  # 3 channels: 125 block rows
    assert same_modes(few, n4sid(y[:, :3], DT, sys_order=4, num_block_rows=125))
    many = ringdown([(0.7, 0.05)], seconds=20, n_channels=45)
    on_10 = n4sid(many, DT, sys_order=4, num_block_rows="auto", n_components=10)
    assert same_modes(on_10, n4sid(many, DT, sys_order=4, num_block_rows=45, n_components=10))


def test_both_auto_and_an_order_above_what_the_block_rows_hold_are_refused():
    y = ringdown([(0.7, 0.05)], seconds=20, n_channels=4)
    with pytest.raises(ValueError, match="both"):
        n4sid(y, DT, num_block_rows="auto", n_components="auto")
    n4sid(y, DT, sys_order=20, num_block_rows=5)
    with pytest.raises(ValueError, match="Model order"):
        n4sid(y, DT, sys_order=21, num_block_rows=5)  # 5 block rows on 4 channels hold 20 states


# --- the module, driven by hand --------------------------------------------------------------------


def test_nothing_until_the_window_has_filled_then_once_a_second():
    module = N4SIDModule(window_s=10, sys_order=6)
    published = results(module, frames(ringdown([(0.5, 0.05), (1.2, 0.10)], seconds=13)))
    assert len(published) == 4  # at 10 s (the window full), 11, 12 and 13 s, less the last frame's 20 ms
    first = published[0]
    assert first.timestamp == T0 + timedelta(seconds=10 - DT) and first.app.name == "n4sid"
    assert [c.station for c in first.result.channels] == [f"s{i}" for i in range(6)]
    assert all(c.used for c in first.result.channels) and first.result.channels[0].analog == "a0"
    assert len(first.result.modes) == 6
    assert len(first.result.modes[0].shape_magnitude) == 6


def test_a_lightly_damped_mode_is_an_emergency_but_raises_no_alarm():
    module = N4SIDModule(window_s=10, sys_order=4)
    messages = [m for frame in frames(ringdown([(0.7, 0.02)], seconds=12)) for m in module.run(frame)]
    assert all(isinstance(m, ModeEstimationResult) for m in messages)  # the alarms are the mode bank's
    (freq, damping), *_ = em_modes(messages[0])
    assert freq == pytest.approx(0.7, abs=0.01) and damping == pytest.approx(0.02, abs=0.005)
    assert {r.result.status for r in messages} == {"Emergency"}


def test_a_well_damped_mode_is_ok_and_a_moderately_damped_one_an_alert():
    ok = results(N4SIDModule(window_s=10, sys_order=4), frames(ringdown([(0.7, 0.15)], seconds=10)))
    alert = results(N4SIDModule(window_s=10, sys_order=4), frames(ringdown([(0.7, 0.05)], seconds=10)))
    assert ok[-1].result.status == "OK" and alert[-1].result.status == "Alert"


def test_a_channel_with_a_long_gap_is_left_out_and_zero_counts_as_missing():
    y = ringdown([(0.5, 0.05)], seconds=10)
    y[100:150, 1] = np.nan  # 1 s missing
    y[200:210, 3] = 0.0  # 0.2 s of a PMU with no lock
    y[300:302, 4] = np.nan  # 40 ms: interpolated
    (result,) = results(N4SIDModule(window_s=10, sys_order=4), frames(y))
    assert [c.used for c in result.result.channels] == [True, False, True, False, True, True]
    shape = result.result.modes[0]
    assert shape.shape_magnitude[1] is None and shape.shape_angle_deg[3] is None
    assert shape.shape_magnitude[4] is not None


def test_nothing_is_published_with_too_few_usable_channels():
    y = ringdown([(0.5, 0.05)], seconds=10, n_channels=3)
    y[:, 1:] = np.nan
    assert results(N4SIDModule(window_s=10, sys_order=4), frames(y)) == []


def test_a_stream_with_no_frequency_columns_publishes_nothing():
    h = PmuHeader(station=["A"], channel=["V"], measurement=["V_Magnitude"], units=["kV"], data_rate=RATE)
    stream = [PmuFrame(mRID="t", timestamp=T0 + timedelta(seconds=k * DT), header=h, values=[400.0]) for k in range(600)]
    assert results(N4SIDModule(window_s=10), stream) == []


def test_reset_starts_the_window_over():
    module = N4SIDModule(window_s=10, sys_order=4)
    y = ringdown([(0.7, 0.02)], seconds=10)
    assert len(results(module, frames(y))) == 1
    module.reset()
    assert results(module, frames(y[:-1], start=100)) == []  # one frame short of a full window again


def test_a_replay_played_across_an_outage_waits_for_a_full_window_after_it():
    module = N4SIDModule(window_s=10, sys_order=4)
    y = ringdown([(0.7, 0.02)], seconds=12)
    assert len(results(module, frames(y))) == 3
    back = 3 * 86400.0
    assert results(module, frames(y[:499], start=back)) == []  # the window still holds frames from before it
    (first, *_) = results(module, frames(y[499:], start=back + 499 * DT))
    assert first.timestamp - T0 < timedelta(seconds=back + 11) and all(c.used for c in first.result.channels)


def test_the_module_identifies_on_principal_components_with_n_components():
    module = N4SIDModule(window_s=20, sys_order=4, num_block_rows=20, n_components=8)
    (result,) = results(module, frames(ringdown([(0.7, 0.05)], seconds=20, n_channels=60)))
    assert module.parameters["n_components"] == 8
    assert len(result.result.channels) == 60 and len(result.result.modes[0].shape_magnitude) == 60
    assert em_modes(result)[0][0] == pytest.approx(0.7, abs=0.01)


def test_by_default_a_grid_with_many_channels_gets_10_components_and_the_most_block_rows():
    """60 channels in a 20 s window at 50 Hz: 10 principal components, with the 45 block rows that fit them."""
    module = N4SIDModule()
    assert module.parameters.items() >= {"sys_order": 20, "num_block_rows": "auto", "n_components": 10}.items()
    y = ringdown([(0.7, 0.05)], seconds=20, n_channels=60)
    (result,) = results(module, frames(y))
    assert all(c.used for c in result.result.channels) and len(result.result.modes[0].shape_magnitude) == 60
    assert em_modes(result)[0][0] == pytest.approx(0.7, abs=0.01)
    expected = n4sid(y, DT, sys_order=20, num_block_rows=45, n_components=10)
    assert [m.eigenvalue_imag for m in result.result.modes] == pytest.approx(expected["eigs"].imag)


def test_a_window_too_short_for_its_channels_is_refused():
    y = ringdown([(0.5, 0.05)], seconds=4, n_channels=6)  # 200 samples; 10 block rows need 2*10*7-1 = 139
    n4sid(y, DT, sys_order=4, num_block_rows=10)
    with pytest.raises(ValueError, match="too few"):
        n4sid(y, DT, sys_order=4, num_block_rows=15)  # needs 2*15*7-1 = 209


# --- the module, hosted ----------------------------------------------------------------------------


async def test_n4sid_hosted_over_the_transport():
    """Over the in-memory transport, which round-trips every message through JSON: a channel with no
    mode shape (nulls) must survive it."""
    y = ringdown([(0.7, 0.05)], seconds=3)
    y[50:100, 2] = np.nan
    broker = InMemoryTransport()
    task = asyncio.create_task(ModuleHost(lambda: N4SIDModule(window_s=3, sys_order=4), broker, app="grid-monitor").serve())
    await asyncio.sleep(0)
    with broker.subscribe(ModeEstimationResult, app="grid-monitor", key="live.rtsim") as published:
        for frame in frames(y):
            await broker.publish(frame, app="grid-monitor", key="live.rtsim")  # a burst: maxsize holds it
        key, result = await asyncio.wait_for(published.get(), 30)
    await cancel_and_wait(task)
    assert key == "live.rtsim" and result.app.name == "n4sid"
    assert result.result.channels[2].used is False and result.result.modes[0].shape_magnitude[2] is None
    assert em_modes(result)[0][0] == pytest.approx(0.7, abs=0.02)
