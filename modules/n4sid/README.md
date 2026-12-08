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
`Alert` below 7 %, `OK` otherwise. It raises no alarm: one window's damping is too noisy, and a
window spanning a step in the grid gives modes with damping far below zero. The alarms are the mode
bank's (`mode-bank`), which clusters these estimates over minutes and follows each mode's
excitation.

| | Message | Defined in |
|---|---|---|
| Reads | `PmuFrame` | `pswamp_models.pmu` |
| Emits | `ModeEstimationResult` (body `ModeEstimationBody`) | `pswamp_models.n4sid` |
| Accepts | no command | |

**Parameters**, all constructor arguments:

| Parameter | Default | |
|---|---|---|
| `window_s` | 20 s | the window each identification uses |
| `eval_freq` | 1 per second | identifications per second of message time |
| `sys_order` | 10 | order of the identified model: the number of eigenvalues |
| `num_block_rows` | 10 | block rows of the Hankel matrices |
| `max_gap` | 0.1 s | the longest gap in a channel that is interpolated |
| `max_missing_frac` | 0.05 | the largest fraction of a channel's window that may be missing |
| `min_channels` | 2 | the fewest usable channels an identification is run with |
| `n_components` | `"auto"` | the principal components to identify on: `"auto"`, a number, or none (the channels) |

The window and step are what the mode bank is tuned for (20 s every second, as in the experiments on
TOPS simulations). The order and block rows are the desktop application's: the experiments' 40 block
rows do not fit 45 channels in 20 s. N4SID needs at least `2 * num_block_rows * (channels + 1) - 1`
samples in a window: with 10 block rows at 50 Hz, a 20 s window takes up to 49 channels.
With more, the default identifies on principal components instead (below); with `n_components`
none, the window is refused (an error on the tray).

**Many channels.** A window with more usable channels than fit is identified on its first
principal components instead of on its channels, as many as fit (`n_components="auto"`, the
default); a number fixes how many, whether or not the channels fit. The channels are not scaled, so
they should share a unit, as frequencies do. Each channel's mean is removed on both paths, so the
modes do not depend on which one a window takes, and no eigenvalue goes to the 50 Hz. The shortest window and the cost then depend on `n_components`
instead of the number of channels, and the mode shapes, amplitude and forcing are still per channel
and in its units. In the experiments (150 synthetic channels, three inter-area modes and a local
one, 20 s windows), 10-20 components with 20 block rows matched or beat the channels, 5 components
lost modes, and a local mode that few channels see is the first to go when there are too few.

Nothing is published until the window has filled. A channel with a longer gap or more missing data
than allowed is left out of that identification (`channels[i].used` is false, its mode shape null);
a zero frequency (a PMU with no lock) counts as missing. While fewer than `min_channels` channels are
usable, nothing is published. A frame with a new layout starts the window over, as `reset` does.

**Cost.** The identification grows quickly with the number of channels: about 0.13 s for the live
grid's 45 channels over 20 s at 50 Hz (0.3 s over 45 s), with one BLAS thread. The image sets `OPENBLAS_NUM_THREADS=1`; without it, on a
machine with many cores, the same evaluation can be ten times slower. The module is `blocking`, so
it runs in a thread of its host, and its input queue holds 10 s of frames (`maxsize = 500`), so
that frames arriving during an evaluation are not dropped, which would put gaps in the window. An
evaluation that takes longer than `1 / eval_freq` still makes it fall behind (the tray says so).
Shorten the window, or lower `eval_freq`, for a stream with many frequency channels.

**Single windows are noisy.** Under ambient excitation, the damping identified from one window
scatters by several percentage points around the true value, so the status, which follows each
window as the desktop application's does, can flip between evaluations. On the live grid, a window
that spans a load step gives an `Emergency` for a few seconds.

The numerics (`core.py`) are plain numpy and scipy. The subspace identification is that of the
`nfoursid` package (MIT License), output-only, written out here so that its pandas and matplotlib
imports stay out of the worker.

## From a script

No server, transport or event loop: `process` is plain synchronous code.

```python
from pswamp_modules.n4sid import N4SIDModule

module = N4SIDModule()
for frame in frames:
    for message in module.run(frame):          # once a second, once the window has filled
        for mode in message.result.modes:
            mode.frequency_hz, mode.damping
```

## Examples

`examples/run_n4sid.py` runs the module over a synthetic stream with two modes of known frequency
and damping:

    uv run python modules/n4sid/examples/run_n4sid.py

## Tests

`uv run pswamp test module n4sid` (also part of `uv run pswamp test server`).
