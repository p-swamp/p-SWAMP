"""The mode bank module: ``PmuFrame`` and ``ModeEstimationResult`` in, ``ModeBankResult`` and
``AlarmEvent`` out.

The online mode bank of the oscillation monitoring experiments (``modeaveraging.mode_bank``; the
design is ``modeaveraging/doc/online_mode_bank.md``) as a module, chained on the ``n4sid`` module.
Two inputs, each with a handler of its own:

- **Each N4SID estimate** (``ModeEstimationResult``, about once a second) updates the bank: its
  modes in the electromechanical band join a sliding history of ``horizon`` seconds, which is
  clustered again (``core.OnlineModeBank``). Each cluster is a mode, which keeps its id from one update
  to the next. A mode found only from the latest ``short_horizon`` seconds is tentative until the
  clustering of the whole horizon finds it too. The excitation filter is rebuilt for the new modes,
  keeping each known mode's state. A result is published after each update, with what changed.
- **Each frame** (``PmuFrame``, the frequency columns) goes through the excitation Kalman filter
  (``core.ExcitationTracker``), which follows the phasor z of every mode in the bank, active and
  dormant. Each mode's alarm (``core.ExcitationAlarm``) is updated from |z| and the mode's damping:
  a mode is excited once |z| has been above ``excitation_on`` for ``min_duration`` seconds, until it
  falls below ``excitation_off``; an excited mode damped below ``damping_emergency`` is an
  Emergency, below ``damping_alert`` an Alert. A tentative mode gives at most an Alert, since its
  damping comes from the first estimates of an oscillation, which are biased low. A result is also
  published when a mode's level changes.

Each mode's level goes through an ``AlarmRaiser`` of its own: an ``AlarmEvent`` ``init`` when it
reaches Alert or Emergency, and ``not_critical`` once it has been OK for ``alarm_hold_s``. A mode
removed from the bank, a ``reset`` and a new layout clear the alarms left open.

Time is message time, never the wall clock, so a replay raises the alarms the live feed did. The
filter and the bank count seconds from the first frame of the layout. An estimate is matched to the
frames by its layout (``header_id``); one of another layout is ignored. The excitation thresholds
are in the frequency's unit, Hz.

Estimates arrive a little after the window they come from has ended (N4SID takes a while), so the
filter is rebuilt at the time of the latest frame, which is the time its phasors are at.

Confirmed modes are never removed in the experiments; here a mode not found for ``max_dormant``
seconds is, so that the bank and the filter do not grow for as long as the server runs.

``process`` is plain synchronous code; the same module runs hosted, or from a script::

    for message in messages:              # frames and estimates, in the order they were published
        for out in module.run(message):
            ...                           # a ModeBankResult, or an AlarmEvent
"""

import math
from datetime import datetime, timedelta

import numpy as np

from pswamp_core.alarms import AlarmRaiser
from pswamp_core.modules import Module, on
from pswamp_models.common import AlarmEvent, AppStatus
from pswamp_models.mode_bank import BankMode, ModeBankBody, ModeBankEvent, ModeBankResult
from pswamp_models.n4sid import ModeChannel, ModeEstimationResult
from pswamp_models.pmu import PmuFrame
from pswamp_modules.mode_bank.core import ExcitationAlarm, ExcitationTracker, OnlineModeBank

__all__ = ["ModeBankModule"]

LEVELS: tuple[AppStatus, ...] = ("OK", "Alert", "Emergency")

# The bank's parameters, as tuned in the experiments (modeaveraging/dev/5_tops_k2a.py), for 20 s
# N4SID windows every second. The thresholds in Hz are the experiments' in mHz.
BANK = dict(
    horizon=120.0,  # seconds of estimates clustered
    eps=0.35,  # DBSCAN eps: mode shape distance + freq_weight * frequency distance [Hz]
    freq_weight=math.pi,  # weight of the frequency distance [1/Hz]
    min_frac=0.3,  # a mode needs estimates from this fraction of the windows a horizon holds
    band=(0.1, 2.0),  # frequencies kept [Hz]
    n_damping=15,  # a mode's damping is the median of its latest n_damping estimates
    short_horizon=15.0,  # seconds of the short clustering, which finds tentative modes
    short_eps=0.15,
    short_min_frac=0.7,
    strong_amplitude=0.05,  # smallest N4SID amplitude for the strong clustering [Hz]
    strong_min_samples=2,
    max_dormant=1800.0,  # seconds a confirmed mode may go unfound before it is removed
)
ALARM = dict(
    excitation_on=0.03,  # |z| above which a mode becomes excited [Hz]
    excitation_off=0.02,  # |z| below which it is no longer [Hz]
    min_duration=2.0,  # seconds |z| must stay above excitation_on
    damping_alert=0.05,
    damping_emergency=0.03,
)
ALARM_HOLD_S = 15.0  # seconds a mode must be OK before its alarm is no longer critical


def _finite(value: float) -> float | None:
    """A float for the wire: ``None`` for NaN or infinity, which JSON cannot carry."""
    value = float(value)
    return value if math.isfinite(value) else None


def _nan(value: float | None) -> float:
    return math.nan if value is None else value


class ModeBankModule(Module):
    name = "mode-bank"
    inputs = (PmuFrame, ModeEstimationResult)
    outputs = (ModeBankResult, AlarmEvent)
    blocking = True
    #: 10 s of frames at 50 Hz: frames and estimates share the queue, so a deep one keeps an estimate
    #: from being dropped behind frames while a bank update runs.
    maxsize = 500

    def __init__(self, alarm_hold_s=ALARM_HOLD_S, **parameters):
        super().__init__()
        unknown = set(parameters) - set(BANK) - set(ALARM)
        if unknown:
            raise TypeError(f"unknown parameters: {sorted(unknown)}")
        self.bank_parameters = {key: parameters.get(key, value) for key, value in BANK.items()}
        self.alarm_parameters = {key: parameters.get(key, value) for key, value in ALARM.items()}
        self.alarm_hold_s = alarm_hold_s
        self.parameters = {**self.bank_parameters, **self.alarm_parameters, "alarm_hold_s": alarm_hold_s}
        self._raisers: dict[int, AlarmRaiser] = {}
        #: Raisers whose alarms a reset, a new layout or a removed mode left open, with why: cleared at
        #: the next frame.
        self._retired: list[tuple[AlarmRaiser, str | None]] = []
        self.reset()

    def reset(self) -> None:
        self._header_id: str | None = None
        self._retire_all()

    def _retire_all(self) -> None:
        """Forget the bank, the filter and the alarms: the stream they came from is gone."""
        for mode_id in list(self._raisers):
            self._retire(mode_id)
        self._columns: list[int] = []
        self._channels: list[ModeChannel] = []
        self.bank: OnlineModeBank | None = None
        self.tracker: ExcitationTracker | None = None
        self._excitation: dict[int, ExcitationAlarm] = {}
        self._level: dict[int, AppStatus] = {}
        self._t0: datetime | None = None
        self._t = 0.0  # the latest frame [s since _t0]

    def _retire(self, mode_id: int, why: str | None = None) -> None:
        raiser = self._raisers.pop(mode_id)
        raiser.reset()  # its active alarm, if any, is cleared by the next flush
        self._retired.append((raiser, why))
        self._excitation.pop(mode_id, None)
        self._level.pop(mode_id, None)

    def _flush(self, timestamp: datetime) -> list[AlarmEvent]:
        cleared = [
            event if why is None else event.model_copy(update={"message": why})
            for raiser, why in self._retired
            for event in raiser.flush(timestamp)
        ]
        self._retired.clear()
        return cleared

    def _new_layout(self, frame: PmuFrame) -> None:
        self._retire_all()
        header = frame.header
        self._header_id = header.header_id
        self._columns = header.columns(measurement="f")
        self._channels = [
            ModeChannel(
                station=header.station[i],
                channel=header.channel[i],
                analog=header.analog[i] if header.analog else None,
                used=False,
            )
            for i in self._columns
        ]
        self._dt = 1.0 / header.data_rate
        self._t0 = frame.timestamp

    # --- frames: the excitation filter and the alarms ------------------------------------------

    @on(PmuFrame)
    def on_frame(self, frame: PmuFrame) -> list[ModeBankBody | AlarmEvent]:
        out: list = self._flush(frame.timestamp)
        if frame.header.header_id != self._header_id:
            self._new_layout(frame)
        if not self._columns:
            return out  # no frequency channels in this stream

        y = np.array([frame.values[i] for i in self._columns], dtype=float)
        y[y == 0] = np.nan  # a PMU with no lock
        t = (frame.timestamp - self._t0).total_seconds()
        if self.tracker is None:
            if np.isnan(y).all():
                return out
            # The averages start at the first values; a channel with none at the mean of the others,
            # which keeps NaN out of the filter's state.
            self.tracker = ExcitationTracker(self._dt, y0=np.where(np.isnan(y), np.nanmean(y), y))
        self.tracker.update(t, y)
        self.tracker.predict(t)
        self._t = t

        changed = False
        for mode_id, z in self.tracker.z.items():
            mode = self.bank.modes[mode_id]
            alarm = self._excitation.setdefault(mode_id, ExcitationAlarm(**self.alarm_parameters))
            level = alarm.update(t, abs(z), mode.damping)
            status = LEVELS[min(level, 1) if mode.tentative else level]
            changed |= status != self._level.get(mode_id, "OK")
            self._level[mode_id] = status
            raiser = self._raisers.setdefault(
                mode_id, AlarmRaiser(self.identity, alarm_on=("Alert", "Emergency"), hold_s=self.alarm_hold_s)
            )
            event = raiser.update(status, frame.timestamp)
            if event is not None:
                out.append(self._described(event, mode))
        if changed:
            out.append(self._body([]))
        return out

    def _described(self, event: AlarmEvent, mode) -> AlarmEvent:
        what = f"Mode {mode.id} at {mode.freq:.2f} Hz, damping {100 * mode.damping:.1f} %"
        subject = {"mode_id": int(mode.id)}  # a plain int: model_copy does not validate, and numpy's is no JSON
        if event.type == "init":
            return event.model_copy(update={"message": f"{what}: excited, {event.status}.", "subject": subject})
        return event.model_copy(update={"message": f"{what}: no longer excited.", "subject": subject})

    # --- estimates: the bank ---------------------------------------------------------------------

    @on(ModeEstimationResult)
    def on_estimate(self, estimate: ModeEstimationResult) -> list[ModeBankBody | AlarmEvent]:
        body = estimate.result
        if self.tracker is None or body.header_id != self._header_id:
            return []  # before the first frame of this layout, or from another layout
        if self.bank is None:
            window_step = 1.0 / estimate.parameters.get("eval_freq", 1.0)
            self.bank = OnlineModeBank(len(self._columns), window_step=window_step, **self.bank_parameters)

        eigs = np.array([complex(_nan(m.eigenvalue_real), _nan(m.eigenvalue_imag)) for m in body.modes])
        shapes = np.array(
            [
                [_nan(a) * np.exp(1j * np.deg2rad(_nan(b))) for a, b in zip(m.shape_magnitude, m.shape_angle_deg)]
                for m in body.modes
            ]
        ).reshape(len(body.modes), len(self._columns))
        amplitudes = np.array([_nan(m.amplitude) for m in body.modes])
        t_estimate = (estimate.timestamp - self._t0).total_seconds()

        changes = self.bank.update(t_estimate, eigs, shapes, amplitudes)
        for kind, mode_id in changes:
            if kind == "removed" and mode_id in self._raisers:
                self._retire(mode_id, f"Alarm cleared: mode {mode_id} was removed from the bank.")
        # At the latest frame's time: the filter's phasors are at it, and the estimate is older.
        self.tracker.set_modes(self._t, self.bank.modes.values())
        return [self._body(changes)]

    # --- the result ------------------------------------------------------------------------------

    def _at(self, seconds: float) -> datetime:
        return self._t0 + timedelta(seconds=float(seconds))

    def _body(self, changes) -> ModeBankBody:
        z = self.tracker.z if self.tracker is not None else {}
        pod = self.tracker.pod if self.tracker is not None else None
        used = ~pod.excluded_channels if pod is not None else np.zeros(len(self._columns), dtype=bool)
        modes = [
            BankMode(
                id=mode.id,
                frequency_hz=float(mode.freq),
                damping=_finite(mode.damping),
                shape_magnitude=[_finite(v) for v in np.abs(mode.mode_shape)],
                shape_angle_deg=[_finite(v) for v in np.degrees(np.angle(mode.mode_shape))],
                active=mode.active,
                tentative=mode.tentative,
                first_seen=self._at(mode.first_seen),
                last_seen=self._at(mode.last_seen),
                excitation=_finite(abs(z[mode.id])) if mode.id in z else None,
                level=self._level.get(mode.id, "OK"),
            )
            for mode in sorted(self.bank.modes.values(), key=lambda m: m.id)
        ] if self.bank is not None else []  # fmt: skip
        status = max((m.level for m in modes), key=LEVELS.index, default="OK")
        return ModeBankBody(
            header_id=self._header_id,
            channels=[c.model_copy(update={"used": bool(u)}) for c, u in zip(self._channels, used)],
            modes=modes,
            events=[ModeBankEvent(kind=kind, mode_id=mode_id) for kind, mode_id in changes],
            status=status,
        )
