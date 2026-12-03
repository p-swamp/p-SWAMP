# mode-bank

`pswamp-mode-bank`, package `pswamp_modules.mode_bank`, class `ModeBankModule`, entry point
`mode-bank` (group `pswamp.modules`).

The online mode bank of the oscillation monitoring experiments (`modeaveraging.mode_bank`, outside
this repo; its design is `modeaveraging/doc/online_mode_bank.md`) as a module, chained on `n4sid`.
One N4SID window gives noisy modes, and spurious ones; the bank clusters the estimates of the last two
minutes into modes that keep an identity, follows how much each is excited now with a Kalman filter
over every frame, and raises an alarm when a poorly damped mode is excited. It owns the oscillation
alarms: `n4sid` raises none.

| | Message | Defined in |
|---|---|---|
| Reads | `PmuFrame`, `ModeEstimationResult` (from `n4sid`) | `pswamp_models.pmu`, `pswamp_models.n4sid` |
| Emits | `ModeBankResult` (body `ModeBankBody`), `AlarmEvent` | `pswamp_models.mode_bank`, `pswamp_models.common` |
| Accepts | no command | |

**Each N4SID estimate** (once a second) updates the bank. The estimates with a frequency in 0.1-2 Hz
join a history of `horizon` seconds, which is clustered again with DBSCAN on mode shape and frequency.
A cluster with estimates from `min_frac` of the windows is a mode; each mode keeps its id from one
update to the next, by the estimates it shares with the previous clustering. To find a new mode
sooner, the latest `short_horizon` seconds are clustered again: a mode found only there is
*tentative*, until the whole horizon finds it too. A mode not found is *dormant*, and keeps its
values; a dormant mode found again is *revived*. A tentative mode not found for `short_horizon`, and a
confirmed one not found for `max_dormant`, is removed. A result is published after each update, with
the events (`new`, `tentative`, `confirmed`, `revived`, `dormant`, `removed`).

**Each frame** goes through the excitation Kalman filter, which follows the phasor z of every mode in
the bank, active or dormant, so that a known mode excited again is seen at once. A mode is *excited*
once |z| has been above `excitation_on` for `min_duration` seconds, until it falls below
`excitation_off`. An excited mode damped below `damping_emergency` is an Emergency, below
`damping_alert` an Alert; a tentative mode gives at most an Alert, since the first estimates of an
oscillation give too low a damping. A result is also published when a mode's level changes; its
`status` is the highest level. Each mode raises its own alarm: `AlarmEvent` `init` on Alert or
Emergency, `not_critical` once it has been OK for `alarm_hold_s`. An alarm names its mode in its
`subject`, `{"mode_id": <id>}` (ADR-020), as well as in its message. A removed mode, a `reset` and a new
layout clear the alarms left open.

**Parameters**, all constructor arguments. The defaults are those tuned in the experiments, for
`n4sid`'s 20 s windows every second; the thresholds in Hz are the experiments' in mHz.

| Parameter | Default | |
|---|---|---|
| `horizon` | 120 s | the history that is clustered |
| `eps` | 0.35 | DBSCAN eps, on mode shape distance + `freq_weight` x frequency distance |
| `freq_weight` | pi per Hz | weight of the frequency distance |
| `min_frac` | 0.3 | a mode needs estimates from this fraction of the windows a horizon holds |
| `band` | 0.1-2 Hz | the frequencies kept |
| `n_damping` | 15 | a mode's damping is the median of its latest `n_damping` estimates |
| `short_horizon`, `short_eps`, `short_min_frac` | 15 s, 0.15, 0.7 | the short clustering, which finds tentative modes |
| `strong_amplitude`, `strong_min_samples` | 0.05 Hz, 2 | a third clustering of the estimates with a large N4SID amplitude, which needs only 2 windows; `None` turns it off |
| `max_dormant` | 1800 s | how long a confirmed mode may go unfound before it is removed; `None`: never |
| `excitation_on`, `excitation_off` | 0.03 Hz, 0.02 Hz | \|z\| above which a mode becomes excited, and below which it no longer is |
| `min_duration` | 2 s | how long \|z\| must stay above `excitation_on` |
| `damping_alert`, `damping_emergency` | 5 %, 3 % | the damping below which an excited mode is an Alert, an Emergency |
| `alarm_hold_s` | 15 s | how long a mode must be OK before its alarm is no longer critical |

**Cost.** With the live grid's 45 channels and 8 modes, the filter takes about 0.13 ms a frame, and
an update with a full horizon (about 1000 estimates) about 30 ms, with one BLAS thread. The module is
`blocking`; frames and estimates share an input queue of 500 (10 s of frames), so that an estimate is
not dropped behind frames.

**Departures from the experiments.** The bank, filter and alarm give the same results as
`modeaveraging` (DBSCAN and the Kalman filter are written out, so that scikit-learn and filterpy,
which needs matplotlib, stay out of the worker). Added here: confirmed modes are removed after
`max_dormant` (`None` restores the experiments' never); time is message time from the first frame of
the layout; the filter is rebuilt at the latest frame's time, since an estimate arrives a little after
its window; a channel with no value at the first frame starts the filter's average at the mean of the
others.

**On the live grid simulation**, over a Nordic44 model with governors, exciters and stabilisers
(a 20 % step of the largest load), the bank finds the 0.69 Hz and 0.90 Hz modes (about
3.5 % damping) 10 s after the step, and confirms them 20 s after; the swings are a few mHz, so there
is no alarm. The simulation has no noise: once it is still, N4SID fits a mode at 0.33 Hz (about 25 %
damping) to the rounding, which the bank keeps as a mode. Without governors (LazyCIM's Nordic44), the
frequency falls about 0.6 Hz after the step and stays there; that leaks into the filter, |z| ripples
at the mode's period, and an excited mode does not stay above `excitation_on` for long enough to
raise its alarm. LazyCIM's model is the live grid's default (`PSWAMP_CIM_PATH` unset).

## From a script

No server, transport or event loop. Hand the module the frames and the estimates in the order a host
would (`examples/run_mode_bank.py`):

```python
for frame in frames:
    for message in [frame, *n4sid.run(frame)]:
        for out in bank.run(message):      # ModeBankResult or AlarmEvent
            ...
```

## Examples

`examples/run_mode_bank.py` runs `n4sid` and the bank over a synthetic stream with one poorly
damped mode, excited for 30 s:

    uv run --package pswamp-mode-bank --extra examples python modules/mode-bank/examples/run_mode_bank.py

## Tests

`uv run pswamp test module mode-bank` (also part of `uv run pswamp test server`).
