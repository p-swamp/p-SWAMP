# n4sid

`pswamp-n4sid`, package `pswamp_modules.n4sid`, class `N4SIDModule`, entry point `n4sid`
(group `pswamp.modules`).

The N4SID mode estimation module: the desktop package's `N4SIDApp` (`pswamp.monitoring.n4sid`)
as a module, with the estimation of the oscillation monitoring experiments (`modeaveraging.n4sid`,
outside this repo): missing data is tolerated, and each mode comes with its amplitude and forcing.

It keeps the last `window_s` seconds of every frequency column of the stream (measurement `f`), and
`eval_freq` times a second of message time identifies a state-space model of order `sys_order` from
them with output-only N4SID. Every eigenvalue of that model is published, with its frequency,
damping ratio, amplitude at the end of the window, forcing intensity and observability mode shape
(magnitude and angle per channel). The electromechanical modes (0.1-2 Hz) come first, least damped
first. The result's `status` is `Emergency` when an electromechanical mode is damped below 3 %,
`Alert` below 7 %, `OK` otherwise; an emergency raises an alarm (`AlarmEvent`), which clears once
there has been none for `alarm_hold_s`.

| | Message | Defined in |
|---|---|---|
| Reads | `PmuFrame` | `pswamp_models.pmu` |
| Emits | `ModeEstimationResult` (body `ModeEstimationBody`), `AlarmEvent` | `pswamp_models.n4sid`, `pswamp_models.common` |
| Accepts | no command | |

**Parameters**, all constructor arguments:

| Parameter | Default | |
|---|---|---|
| `window_s` | 45 s | the window each identification uses |
| `eval_freq` | 1 per second | identifications per second of message time |
| `sys_order` | 10 | order of the identified model: the number of eigenvalues |
| `num_block_rows` | 10 | block rows of the Hankel matrices |
| `max_gap` | 0.1 s | the longest gap in a channel that is interpolated |
| `max_missing_frac` | 0.05 | the largest fraction of a channel's window that may be missing |
| `min_channels` | 2 | the fewest usable channels an identification is run with |
| `alarm_hold_s` | 15 s | how long without an emergency before an alarm is no longer critical |

The defaults are the desktop application's. The experiments on TOPS simulations used a 20 s window,
order 12 and 40 block rows.

Nothing is published until the window has filled. A channel with a longer gap or more missing data
than allowed is left out of that identification (`channels[i].used` is false, its mode shape null);
a zero frequency (a PMU with no lock) counts as missing. While fewer than `min_channels` channels are
usable, nothing is published. A frame with a new layout starts the window over, as `reset` does.

**Cost.** The identification grows quickly with the number of channels. Over 45 s at 50 Hz with
the default order and block rows, one evaluation takes about 0.1 s for 20 channels, 0.3 s for 44
and 1.1 s for 80, with one BLAS thread. The image sets `OPENBLAS_NUM_THREADS=1`; without it, on a
machine with many cores, the same evaluation can be ten times slower. The module is `blocking`, so
it runs in a thread of its host, and its input queue holds 10 s of frames (`maxsize = 500`), so
that frames arriving during an evaluation are not dropped, which would put gaps in the window. An
evaluation that takes longer than `1 / eval_freq` still makes it fall behind (the tray says so).
Shorten the window, or lower `eval_freq`, for a stream with many frequency channels.

**Single windows are noisy.** Under ambient excitation, the damping identified from one window
scatters by several percentage points around the true value. The status, and with it the alarm,
follows each window, as the desktop application's does, so a mode damped near 3 % or 7 % can flip
between statuses from one evaluation to the next.

The numerics (`core.py`) are plain numpy and scipy. The subspace identification is that of the
`nfoursid` package (MIT License), output-only, written out here so that its pandas and matplotlib
imports stay out of the worker.

## From a script

No server, transport or event loop: `process` is plain synchronous code.

```python
from pswamp_modules.n4sid import N4SIDModule

module = N4SIDModule(window_s=20)
for frame in frames:
    for message in module.run(frame):          # once a second, once the window has filled
        for mode in message.result.modes:      # an AlarmEvent has no .modes: check the type
            mode.frequency_hz, mode.damping
```

## Examples

`examples/run_n4sid.py` runs the module over a synthetic stream with two modes of known frequency
and damping:

    uv run python modules/n4sid/examples/run_n4sid.py

## Tests

`uv run pswamp test module n4sid` (also part of `uv run pswamp test server`).
