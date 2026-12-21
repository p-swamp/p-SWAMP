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
| `sys_order` | 20 | order of the identified model: the number of eigenvalues |
| `num_block_rows` | `"auto"` | block rows of the Hankel matrices: `"auto"` (as many as fit) or a number |
| `max_gap` | 0.1 s | the longest gap in a channel that is interpolated |
| `max_missing_frac` | 0.05 | the largest fraction of a channel's window that may be missing |
| `min_channels` | 2 | the fewest usable channels an identification is run with |
| `n_components` | 10 | the most signals to identify on: a number (principal components if there are more channels), `"auto"`, or none (the channels) |

The window and step are what the mode bank is tuned for (20 s every second, as in the experiments on
TOPS simulations). N4SID needs at least `2 * num_block_rows * (signals + 1) - 1` samples in a window,
so a window holds either many block rows on few signals or few block rows on many. By default the
module identifies on at most 10 signals: the channels if there are no more, else the first 10
principal components of the channels. It takes as many block rows as fit them (45 for 10 signals in
20 s at 50 Hz, 125 for 3), at order 20.

These defaults are an educated guess from the oscillation monitoring experiments (dev/9 there, on
IEEE 39 simulations and 150 synthetic channels), not yet checked on the live grid:
- The damping of a lightly damped inter-area mode is estimated much better with many block rows:
  with 10 block rows, as the desktop application has, the mode was found in about half the windows
  with a median damping error of 10-19 percentage points; with the most block rows that fit, in
  86-100 % with 2-5 points.
- A local mode that five of 150 channels see needs about 10 components or more; with 5 or 7 it was
  lost.
- At order 12 more block rows lost that local mode; from order 20 they no longer did.

Fewer components (3-7) estimated the inter-area damping a little better still, at the price of the
local modes. `n_components=None` identifies on the channels whatever their number (a window too
short for them is refused, an error on the tray), and `"auto"` takes the configured block rows and as
many components as fit.

**Principal components.** The channels are not scaled, so they should share a unit, as frequencies
do. Each channel's mean is removed on both paths, so the modes do not depend on which one a window
takes, and no eigenvalue goes to the 50 Hz. The shortest window and the cost depend on the number of
signals instead of the number of channels, and the mode shapes, amplitude and forcing are still per
channel and in its units. A local mode that few channels see is the first to go when there are too
few components.

Nothing is published until the window has filled. A channel with a longer gap or more missing data
than allowed is left out of that identification (`channels[i].used` is false, its mode shape null);
a zero frequency (a PMU with no lock) counts as missing. While fewer than `min_channels` channels are
usable, nothing is published: so after an outage of the whole stream longer than `max_gap` (a replay
played across one, however long), until the window holds no frame from before it. A frame with a new layout starts the window over, as `reset` does.

**Cost.** About 0.17 s for the live grid's 45 channels over 20 s at 50 Hz with the defaults, with
one BLAS thread. The block rows that fit grow with the window, and the cost grows faster: over 45 s,
`"auto"` takes 102 block rows and 1.6 s, longer than the step, so set `num_block_rows` (or lower
`eval_freq`) for a long window. The image sets `OPENBLAS_NUM_THREADS=1`; without it, on a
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
