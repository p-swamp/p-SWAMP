"""The mode bank module: N4SID estimates and frequencies in, the modes, their excitation and their
alarms out. The estimates are built by hand (a module's tests import no other module)."""

import asyncio
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from pswamp_core.host import ModuleHost
from pswamp_core.transport import InMemoryTransport
from pswamp_core.util.tasks import cancel_and_wait
from pswamp_models.common import AlarmEvent, AppIdentity
from pswamp_models.mode_bank import ModeBankResult
from pswamp_models.n4sid import ModeChannel, ModeEstimate, ModeEstimationBody, ModeEstimationResult
from pswamp_models.pmu import PmuFrame, PmuHeader
from pswamp_modules.mode_bank import ModeBankModule
from pswamp_modules.mode_bank.core import ExcitationTracker, Mode, OnlineModeBank, dbscan

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
RATE = 50.0
N_CH = 6
SHAPE = np.exp(1j * np.linspace(0, np.pi, N_CH)) * np.linspace(1.0, 0.4, N_CH)  # largest entry 1
HEADER = PmuHeader(
    station=[f"s{i}" for i in range(N_CH)], channel=["f"] * N_CH, measurement=["f"] * N_CH,
    units=["Hz"] * N_CH, data_rate=RATE,
)  # fmt: skip

#: A small bank, so that modes are found in seconds: a horizon of 20 windows needs 6 (min_frac 0.3);
#: a short horizon of 5 needs 4 (short_min_frac 0.7).
SMALL = dict(horizon=20.0, short_horizon=5.0, strong_amplitude=None)
#: The same, but a mode is confirmed only from 12 windows, after it has been excited for a while.
SLOW = {**SMALL, "min_frac": 0.6}


def frames(seconds: float, amplitude=lambda t: 0.1, freq=0.7, start=0.0, header=HEADER) -> list[PmuFrame]:
    """50 Hz plus an oscillation of ``freq`` Hz with mode shape SHAPE and |z| ``amplitude(t)`` [Hz]."""
    out = []
    for k in range(int(round(seconds * RATE))):
        t = start + k / RATE
        y = 50 + amplitude(t) * np.real(SHAPE * np.exp(2j * np.pi * freq * t))
        out.append(PmuFrame(mRID="test", timestamp=T0 + timedelta(seconds=t), header=header, values=y.tolist()))
    return out


def estimate(t: float, freq=0.7, damping=0.02, amplitude=0.1, header=HEADER) -> ModeEstimationResult:
    """One N4SID window ending at ``t``: the mode and its conjugate, as the n4sid module publishes them."""
    omega = 2 * np.pi * freq
    lam = -damping * omega / np.sqrt(1 - damping**2) + 1j * omega

    def mode(sign: int) -> ModeEstimate:
        shape = SHAPE if sign > 0 else SHAPE.conj()
        return ModeEstimate(
            frequency_hz=sign * freq, damping=damping, eigenvalue_real=lam.real, eigenvalue_imag=sign * lam.imag,
            electromechanical=True, amplitude=amplitude, forcing=0.01,
            shape_magnitude=list(np.abs(shape)), shape_angle_deg=list(np.degrees(np.angle(shape))),
        )  # fmt: skip

    channels = [ModeChannel(station=s, channel="f", used=True) for s in header.station]
    return ModeEstimationResult(
        timestamp=T0 + timedelta(seconds=t),
        app=AppIdentity(name="n4sid", uuid="n4sid-1"),
        parameters={"eval_freq": 1.0},
        result=ModeEstimationBody(header_id=header.header_id, channels=channels, modes=[mode(1), mode(-1)], status="OK"),
    )


def run(module: ModeBankModule, stream: list[PmuFrame], estimates=estimate, **kwargs):
    """The frames, with an estimate after each whole second, as a host would see them."""
    out = []
    for frame in stream:
        out += module.run(frame)
        t = (frame.timestamp - T0).total_seconds()
        if abs(t - round(t)) < 1e-9 and estimates is not None:
            out += module.run(estimates(round(t), **kwargs))
    return out


def results(messages) -> list[ModeBankResult]:
    return [m for m in messages if isinstance(m, ModeBankResult)]


def alarms(messages) -> list[AlarmEvent]:
    return [m for m in messages if isinstance(m, AlarmEvent)]


# --- the parts, with plain values -----------------------------------------------------------------


def test_dbscan_puts_a_border_point_in_the_first_cluster_that_reaches_it():
    # Points on a line: two dense groups, and point 3 between them, within eps of both but not core.
    x = np.array([0.0, 0.1, 0.2, 0.5, 0.8, 0.9, 1.0, 5.0])
    labels = dbscan(abs(x[:, None] - x[None, :]), eps=0.3, min_samples=3)
    assert labels.tolist() == [0, 0, 0, 0, 1, 1, 1, -1]


def test_the_tracker_follows_a_mode_s_amplitude():
    tracker = ExcitationTracker(1 / RATE, y0=np.full(N_CH, 50.0))
    tracker.set_modes(0.0, [Mode(0, 0.7, 0.02, SHAPE, set(), 0.0, 0.0)])
    for frame in frames(20, amplitude=lambda t: 0.1):
        t = (frame.timestamp - T0).total_seconds()
        tracker.update(t, np.array(frame.values))
        tracker.predict(t)
    assert abs(tracker.z[0]) == pytest.approx(0.1, rel=0.02)


def test_a_mode_is_tentative_then_confirmed_and_removed_when_dormant_for_too_long():
    bank = OnlineModeBank(N_CH, window_step=1.0, **SMALL, max_dormant=30.0)
    shapes = np.array([SHAPE, SHAPE.conj()])
    lam = -0.02 * 2 * np.pi * 0.7 + 2j * np.pi * 0.7
    events = []
    for t in range(1, 80):
        eigs = np.array([lam, lam.conjugate()]) if t <= 20 else np.empty(0, dtype=complex)
        events += [(t, *e) for e in bank.update(float(t), eigs, shapes[: len(eigs)])]
    kinds = [(kind, mode_id) for _, kind, mode_id in events]
    assert kinds == [("tentative", 0), ("confirmed", 0), ("dormant", 0), ("removed", 0)]
    (dormant_at, *_), (removed_at, *_) = events[-2:]
    assert 30 < dormant_at <= 40  # once too few of its estimates are left in the horizon
    assert removed_at - dormant_at == 30  # last seen the update before it went dormant: 31 s, more than 30


# --- the module, driven by hand -------------------------------------------------------------------


def test_an_excited_lightly_damped_mode_is_an_alert_while_tentative_then_an_emergency():
    module = ModeBankModule(**SLOW)
    messages = run(module, frames(20))
    published = results(messages)
    events = [(e.kind, e.mode_id) for r in published for e in r.result.events]
    assert events[:2] == [("tentative", 0), ("confirmed", 0)]
    final = published[-1].result
    (mode,) = final.modes
    assert mode.frequency_hz == pytest.approx(0.7) and mode.damping == pytest.approx(0.02)
    assert mode.excitation == pytest.approx(0.1, rel=0.05) and mode.level == "Emergency" == final.status
    assert [(a.type, a.status) for a in alarms(messages)] == [("init", "Alert")]  # one alarm, raised as an Alert
    assert alarms(messages)[0].message.startswith("Mode 0 at 0.70 Hz")
    sent = AlarmEvent.model_validate_json(alarms(messages)[0].model_dump_json())
    assert sent.subject == {"mode_id": 0}  # the mode it is about, as data, across the transport
    levels = [m.level for r in published for m in r.result.modes]
    assert levels.index("Alert") < levels.index("Emergency")


def test_a_mode_that_is_not_excited_raises_no_alarm():
    messages = run(ModeBankModule(**SMALL), frames(15, amplitude=lambda t: 0.005))  # 5 mHz < 30 mHz
    assert results(messages)[-1].result.modes[0].level == "OK"
    assert alarms(messages) == []


def test_the_alarm_clears_once_the_oscillation_has_died_out():
    module = ModeBankModule(**SMALL, alarm_hold_s=3.0)
    messages = run(module, frames(30, amplitude=lambda t: 0.1 if t < 15 else 0.0))
    assert [a.type for a in alarms(messages)] == ["init", "not_critical"]
    assert results(messages)[-1].result.status == "OK"


def test_an_estimate_of_another_layout_is_ignored():
    other = PmuHeader(station=["x"] * N_CH, channel=["f"] * N_CH, measurement=["f"] * N_CH, units=["Hz"] * N_CH, data_rate=RATE)
    messages = run(ModeBankModule(**SMALL), frames(10), header=other)
    assert results(messages) == [] and alarms(messages) == []


def test_a_channel_with_no_values_stays_out_of_the_filter():
    stream = frames(15)
    for frame in stream:
        frame.values[2] = None
    final = results(run(ModeBankModule(**SMALL), stream))[-1].result
    assert [c.used for c in final.channels] == [True] * N_CH  # the mode shape is known at every channel
    assert final.modes[0].excitation == pytest.approx(0.1, rel=0.05)  # NaN never reaches the filter's state


def test_reset_clears_the_bank_and_the_alarm_it_left_open():
    module = ModeBankModule(**SMALL)
    assert [a.type for a in alarms(run(module, frames(15)))] == ["init"]
    module.reset()
    after = run(module, frames(1, start=100), estimates=None)
    assert [a.type for a in alarms(after)] == ["not_critical"]
    assert module.bank is None


def test_a_mode_removed_from_the_bank_clears_its_alarm():
    module = ModeBankModule(**SMALL, max_dormant=5.0, alarm_hold_s=1000.0)  # still open when it is removed
    messages = run(module, frames(15))
    messages += run(module, frames(40, amplitude=lambda t: 0.0, start=15), estimates=lambda t: estimate(t, freq=1.5, damping=0.3))
    removed = [e.mode_id for r in results(messages) for e in r.result.events if e.kind == "removed"]
    assert 0 in removed
    assert [a.type for a in alarms(messages)] == ["init", "not_critical"]
    assert alarms(messages)[-1].message == "Alarm cleared: mode 0 was removed from the bank."


# --- the module, hosted ---------------------------------------------------------------------------


class DeepQueue(ModeBankModule):
    maxsize = 2000  # the test publishes 765 messages at once: none may be dropped


async def test_mode_bank_hosted_over_the_transport():
    """Over the in-memory transport, which round-trips every message through JSON."""
    broker = InMemoryTransport()
    task = asyncio.create_task(ModuleHost(lambda: DeepQueue(**SLOW), broker, app="grid-monitor").serve())
    await asyncio.sleep(0)
    with broker.subscribe(ModeBankResult, AlarmEvent, app="grid-monitor", key="live.rtsim") as published:
        for frame in frames(15):
            await broker.publish(frame, app="grid-monitor", key="live.rtsim")
            t = (frame.timestamp - T0).total_seconds()
            if abs(t - round(t)) < 1e-9:
                await broker.publish(estimate(round(t)), app="grid-monitor", key="live.rtsim")
            await asyncio.sleep(0)
        seen = []
        while not any(isinstance(m, AlarmEvent) for m in seen):
            seen.append((await asyncio.wait_for(published.get(), 30))[1])
    await cancel_and_wait(task)
    (alarm,) = [m for m in seen if isinstance(m, AlarmEvent)]
    assert alarm.app.name == "mode-bank" and alarm.status == "Alert"
    assert any(isinstance(m, ModeBankResult) and m.result.modes for m in seen)
