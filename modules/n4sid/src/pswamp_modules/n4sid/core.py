# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""The mode estimation: N4SID on a window of measurements, and what it gives.

``n4sid`` is ``modeaveraging.n4sid.n4sid`` (the oscillation monitoring experiments), and
``fill_gaps`` is that repo's handling of missing data. Plain numpy and scipy, nothing of p-SWAMP, so
it can be checked against the original with the same inputs.

The subspace identification is output-only N4SID as the ``nfoursid`` package (1.0.2, MIT License,
Copyright (c) 2021 Steven van Gemert) computes it: its ``subspace_identification``,
``_get_observability_matrix_decomposition`` and ``_identify_state_space``, with no input and with
the reduced SVD and the R of the QR only (as ``modeaveraging`` already did, being much faster on long
windows). ``nfoursid`` itself is not a dependency: it imports pandas and matplotlib, which have no
business in a headless worker.

``nfoursid``'s license, for the parts derived from it:

    MIT License

    Copyright (c) 2021 Steven van Gemert

    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to deal
    in the Software without restriction, including without limitation the rights
    to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    copies of the Software, and to permit persons to whom the Software is
    furnished to do so, subject to the following conditions:

    The above copyright notice and this permission notice shall be included in all
    copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
    OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
    SOFTWARE.
"""

import numpy as np
import scipy.linalg

__all__ = [
    "fill_gaps",
    "identify",
    "longest_run",
    "max_block_rows",
    "max_signals",
    "modal_amplitude_and_forcing",
    "n4sid",
    "principal_components",
]

#: The electromechanical band [Hz]: the modes sorted first, and the ones a status is set from.
EM_BAND = (0.1, 2.0)


def block_hankel(y: np.ndarray, num_block_rows: int) -> np.ndarray:
    """Block Hankel matrix of ``y`` (samples x channels): column k is ``y[k:k + num_block_rows]`` flattened."""
    n_cols = y.shape[0] - num_block_rows + 1
    return np.stack([y[j : j + n_cols] for j in range(num_block_rows)], axis=1).reshape(n_cols, -1).T


def identify(y: np.ndarray, sys_order: int, num_block_rows: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Output-only N4SID: ``(a, c, covariance)`` of x[k+1] = A x[k] + w, y[k] = C x[k] + v.

    ``covariance`` is that of (v, w), ``[[R, S^T], [S, Q]]``, as ``nfoursid`` returns it.
    """
    i, n = num_block_rows, sys_order
    n_samples, n_y = y.shape
    if n_samples - 2 * i + 1 < 2 * i * n_y:
        # The QR's R would not be square, and R32 and R22 would silently be the wrong blocks.
        raise ValueError(
            f"{n_samples} samples are too few for {n_y} channels and {i} block rows: N4SID needs at least "
            f"{2 * i * n_y + 2 * i - 1} (2 * block rows * (channels + 1) - 1). Use a longer window or fewer block rows."
        )
    if n > i * n_y:
        # The observability matrix has rank i * n_y at most: there would be fewer states than asked for.
        raise ValueError(
            f"Model order {n} is more than {i} block rows on {n_y} signals can identify ({i * n_y}). "
            "Use more block rows or a lower order."
        )
    y_hankel = block_hankel(y, i)
    instrumental = np.concatenate([y_hankel[:, :-i], y_hankel[:, i:]])  # past, future
    r = np.linalg.qr(instrumental.T, mode="r").T
    rows = n_y * i
    r32, r22 = r[-rows:, :-rows], r[:-rows, :-rows]

    observability = r32 @ np.linalg.pinv(r22) @ y_hankel
    _, s, vh = np.linalg.svd(observability, full_matrices=False)
    x = (np.sqrt(s[:n])[:, None] * vh[:n])[:, :-1]  # the state sequence

    last_y = y[i:].T
    x_and_y = np.concatenate([x[:, 1:], last_y[:, :-1]])
    x_now = x[:, :-1]
    ac = (np.linalg.pinv(x_now @ x_now.T) @ x_now @ x_and_y.T).T
    residuals = x_and_y - ac @ x_now
    cov = residuals @ residuals.T / residuals.shape[1]
    q, r_, s_ = cov[:n, :n], cov[n:, n:], cov[:n, n:]
    covariance = np.block([[r_, s_.T], [s_, q]])
    return ac[:n], ac[n:], (covariance + covariance.T) / 2


def max_signals(n_samples: int, num_block_rows: int) -> int:
    """The most signals (channels or components) N4SID identifies on from ``n_samples`` samples:
    ``identify`` needs ``2 * num_block_rows * (signals + 1) - 1`` samples at least."""
    return (n_samples + 1) // (2 * num_block_rows) - 1


def max_block_rows(n_samples: int, n_signals: int) -> int:
    """The most block rows N4SID identifies ``n_signals`` signals with from ``n_samples`` samples (the
    inverse of ``max_signals``)."""
    return (n_samples + 1) // (2 * (n_signals + 1))


def principal_components(y: np.ndarray, n_components: int) -> tuple[np.ndarray, np.ndarray, float]:
    """Project the channels of a window on their ``n_components`` first principal components.

    The channel means are removed first. The channels are not scaled, so they should be in the same
    units (or scaled before), since the components are ranked by variance.

    Returns:
        ``(scores, basis, explained)``: the component signals (n_samples x n_components), the
        components (n_channels x n_components), so that ``y - mean(y) ~ scores @ basis.T``, and the
        fraction of the window's variance that the components hold.
    """
    y_c = y - np.mean(y, axis=0)
    _, s, vh = np.linalg.svd(y_c, full_matrices=False)
    basis = vh[:n_components].T
    explained = float(np.sum(s[:n_components] ** 2) / np.sum(s**2))
    return y_c @ basis, basis, explained


def n4sid(
    y_raw: np.ndarray,
    dt: float,
    sys_order: int = 10,
    num_block_rows: int | str = 10,
    n_components: int | str | None = None,
) -> dict:
    """Run system identification (N4SID) and calculate eigenvalues and observability mode shapes.

    With ``n_components``, the identification runs on the first principal components of the channels
    (``principal_components``) instead of on the channels, and the mode shapes are mapped back to the
    channels. The cost then depends on ``n_components``, not on the number of channels, and so does
    the shortest window ``identify`` accepts. Modes that only a few channels see can be lost if
    ``n_components`` is too low, since the components are ranked by variance over all channels.

    Each channel's mean over the window is removed first.

    Args:
        y_raw: Measurements, shape (n_samples, n_channels). A channel with any NaN is left out, and
            gets NaN mode shapes.
        dt: Sampling time [s].
        num_block_rows: The block rows of the Hankel matrices, or ``"auto"``: as many as fit the window
            for the signals identified on (``max_block_rows``). More block rows see the slow, lightly
            damped modes over a longer horizon, and estimate their damping better (dev/9 in the
            oscillation monitoring experiments).
        n_components: The number of principal components to identify on. ``None``, or at least the
            number of usable channels: identify on the channels. ``"auto"``: on the channels if
            they fit the window (``max_signals``), else on as many components as fit.

    Returns:
        A dict of ``eigs`` (continuous-time, [1/s]), ``mode_shapes`` (n_channels x sys_order),
        ``damping``, ``freq`` [Hz], ``em_idx`` (in the electromechanical band), ``amplitude`` and
        ``forcing`` (``modal_amplitude_and_forcing``, in channel units), each over the eigenvalues:
        those in the electromechanical band first, least damped first, then the rest. And
        ``explained``: the fraction of the variance the principal components hold (1 without them).
    """
    nan_cols = np.any(np.isnan(y_raw), axis=0)
    # The channel means are removed, on the channels as on the principal components: otherwise an
    # offset (50 Hz in a frequency) takes an eigenvalue of its own on the channels but not on the
    # components, and the modes found would change with the path.
    y = y_raw[:, ~nan_cols]
    y = y - np.mean(y, axis=0)
    if n_components == "auto":
        if num_block_rows == "auto":
            raise ValueError('n_components and num_block_rows cannot both be "auto": one sets the other')
        n_components = max_signals(y.shape[0], num_block_rows)
    if n_components is not None and n_components < y.shape[1]:
        y, basis, explained = principal_components(y, n_components)
    else:
        basis, explained = None, 1.0
    if num_block_rows == "auto":
        num_block_rows = max_block_rows(y.shape[0], y.shape[1])

    a, c, covariance = identify(y, sys_order, num_block_rows)
    c_channels = c if basis is None else basis @ c  # c is that of the signals identified on

    # Eigenvectors of A_d and logm(A_d) are the same, so convert the eigenvalues
    # directly (lambda_c = log(lambda_d)/dt) instead of computing logm(A_d).
    eigs_d, rev = np.linalg.eig(a)
    with np.errstate(divide="ignore", invalid="ignore"):
        eigs = np.log(eigs_d.astype(complex)) / dt
        damping = -eigs.real / abs(eigs)
    freq = eigs.imag / (2 * np.pi)

    # Sorting: Lowest damping first. Non-oscillatory eigenvalues are left out of sorting.
    em_idx = (abs(freq) > EM_BAND[0]) & (abs(freq) < EM_BAND[1])
    order = np.concatenate([np.flatnonzero(em_idx)[np.argsort(damping[em_idx])], np.flatnonzero(~em_idx)])
    eigs, damping, freq, rev, em_idx = eigs[order], damping[order], freq[order], rev[:, order], em_idx[order]

    mode_shapes = c_channels @ rev  # Observability mode shapes
    mode_shapes_out = np.full((len(nan_cols), sys_order), np.nan, dtype=complex)
    mode_shapes_out[~nan_cols, :] = mode_shapes

    # The Kalman filter runs on the signals identified on; the channel mode shapes scale its outputs,
    # so that they are in channel units with principal components too.
    amplitude, forcing = modal_amplitude_and_forcing(a, c, covariance, rev, mode_shapes, y, dt)

    return {
        "eigs": eigs,
        "mode_shapes": mode_shapes_out,
        "damping": damping,
        "freq": freq,
        "em_idx": em_idx,
        "amplitude": amplitude,
        "forcing": forcing,
        "explained": explained,
    }


def modal_amplitude_and_forcing(a, c, covariance, rev, mode_shapes, y, dt):
    """Modal amplitude at the end of the window, and modal forcing intensity, from the identified model.

    The states estimated by N4SID are Kalman filter states, so in theory the model is in innovation
    form, x_{k+1} = A x_k + K e_k, y_k = C x_k + e_k, where Q = K R K^T, S = K R, and K = S R^-1.
    From a finite window this holds only approximately, and A - S R^-1 C can be unstable (spectral
    radius up to 1.02 in the test cases), so that the filter state diverges over the window and the
    amplitudes become as large as 1e14. The gain is therefore the steady-state Kalman gain from the
    Riccati equation with Q, R and S. It is S R^-1 when the model is exactly in innovation form, and
    A - K C is always stable. The Kalman filter is run over the window and its state transformed to
    modal coordinates, q = V^-1 x. Both outputs are scaled by the largest mode shape entry and by 2
    (the conjugate pair), so that they are in measurement units at the channel where the mode is
    largest, and do not depend on how the eigenvectors are normalized. The amplitude then corresponds
    to |z| in PhasorPOD_mod with mode shapes normalized to a largest entry of 1.

    Returns:
        amplitude: Oscillation amplitude of each mode at the end of the window [measurement units].
            NaN if the Riccati equation has no stabilizing solution and A - S R^-1 C is unstable.
        forcing: Standard deviation of the forcing of each mode, as a continuous-time intensity
            [measurement units/sqrt(s)]. For a mode with eigenvalue lambda in steady state, the
            RMS amplitude is approximately forcing/sqrt(-2 Re(lambda)).
    """
    n_x = a.shape[0]
    n_y = c.shape[0]
    r = covariance[:n_y, :n_y]
    s = covariance[n_y:, :n_y]
    q = covariance[n_y:, n_y:]
    try:
        p = scipy.linalg.solve_discrete_are(a.T, c.T, q, r, s=s)
        k = (a @ p @ c.T + s) @ np.linalg.pinv(c @ p @ c.T + r)
    except (np.linalg.LinAlgError, ValueError):  # No stabilizing solution
        k = s @ np.linalg.pinv(r)

    w = np.linalg.inv(rev)
    scale = 2 * np.max(abs(mode_shapes), axis=0)
    if max(abs(np.linalg.eigvals(a - k @ c))) < 1:
        x = np.zeros(n_x)
        for y_k in y:
            x = a @ x + k @ (y_k - c @ x)
        amplitude = scale * abs(w @ x)
    else:
        amplitude = np.full(n_x, np.nan)
    forcing = scale * np.sqrt(np.real(np.diag(w @ q @ w.conj().T)) / dt)
    return amplitude, forcing


def longest_run(mask: np.ndarray) -> int:
    """Length of the longest run of True values in a boolean array."""
    edges = np.diff(np.concatenate([[0], mask.astype(np.int8), [0]]))
    return int(np.max(np.flatnonzero(edges == -1) - np.flatnonzero(edges == 1), initial=0))


def fill_gaps(t: np.ndarray, y: np.ndarray, dt: float, max_gap: float = 0.1, max_missing_frac: float = 0.05):
    """Put a time window on a uniform time grid and interpolate short gaps.

    Missing frames (gaps in t) and missing values (NaN in y) are both treated as missing samples.
    Channels with longer gaps or more missing samples than allowed are set to NaN.

    Args:
        t: Time stamps [s], shape (n_samples,)
        y: Measurements, shape (n_samples, n_channels)
        dt: Sampling time [s]
        max_gap: Longest gap [s] that is interpolated
        max_missing_frac: Largest fraction of missing samples for a channel to be kept

    Returns:
        Measurements on a uniform time grid from t[0] to t[-1], with gaps filled and invalid channels
        set to NaN. A gap in t longer than max_gap leaves no channel valid: all NaN, in the shape of y.
    """
    max_gap_samples = int(round(max_gap / dt))
    k, first = np.unique(np.round((t - t[0]) / dt).astype(int), return_index=True)
    if np.max(np.diff(k), initial=1) - 1 > max_gap_samples:
        # Before the grid is laid out: across an archive's outage of days it would be gigabytes.
        return np.full_like(y, np.nan)
    y_grid = np.full((k[-1] + 1, y.shape[1]), np.nan, dtype=y.dtype)
    y_grid[k] = y[first]

    idx = np.arange(len(y_grid))
    for j in range(y_grid.shape[1]):
        missing = np.isnan(y_grid[:, j])
        if not missing.any():
            continue
        if missing.mean() > max_missing_frac or longest_run(missing) > max_gap_samples:
            y_grid[:, j] = np.nan
        else:
            y_grid[missing, j] = np.interp(idx[missing], idx[~missing], y_grid[~missing, j])
    return y_grid
