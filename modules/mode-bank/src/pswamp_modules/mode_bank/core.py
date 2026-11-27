# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""The online mode bank: clustering of N4SID window estimates, an excitation Kalman filter over the
modes found, and an alarm per mode.

``OnlineModeBank``, ``ExcitationTracker`` and ``ExcitationAlarm`` are those of the oscillation
monitoring experiments (``modeaveraging.mode_bank``, ``modeaveraging.alarms``; the design is
``modeaveraging/doc/online_mode_bank.md``), with the distances of ``modeaveraging.clustering`` and
the Kalman filter of ``modeaveraging.phasorpod.phasorpod_mod.PhasorPOD_mod``. Plain numpy, nothing of
p-SWAMP, so it can be checked against the original with the same inputs. Two libraries the original
uses are written out instead of depended on, with the same results:

- ``dbscan``: scikit-learn's DBSCAN on a precomputed distance matrix.
- ``KalmanFilter``: the linear Kalman filter of filterpy, as ``PhasorPOD_mod`` uses it (identity
  transition, the Joseph form of the covariance update). filterpy requires matplotlib.
"""

import warnings
from dataclasses import dataclass, field

import numpy as np

__all__ = ["ExcitationAlarm", "ExcitationTracker", "Mode", "OnlineModeBank", "dbscan"]


# --- clustering (modeaveraging.clustering) ---------------------------------------------------------


def distance_matrix_vec(m1, m2, min_common=2):
    """Phase-invariant distance between all pairs of mode shapes (rows of m1 and m2).

    NaN entries (channels missing from an estimate) are allowed: each pair is compared on the
    channels they have in common, normalised over those channels. Pairs with fewer than
    min_common channels in common get NaN distance.

    Returns:
        dist: min over theta of ||m1_i - m2_j*exp(1j*theta)||, with both normalised, in [0, sqrt(2)]
        angle: the minimising theta
    """
    ok1, ok2 = ~np.isnan(m1), ~np.isnan(m2)
    m1, m2 = np.where(ok1, m1, 0), np.where(ok2, m2, 0)
    dot_product = m1 @ np.conj(m2).T  # Missing channels are zero, so this sums over common channels
    norm1 = np.sqrt(abs(m1) ** 2 @ ok2.T)  # Norm of m1_i over the channels it shares with m2_j
    norm2 = np.sqrt(ok1 @ (abs(m2) ** 2).T)
    with np.errstate(invalid="ignore", divide="ignore"):
        dist = np.sqrt(np.maximum(2 - 2 * abs(dot_product) / (norm1 * norm2), 0))
    dist[ok1.astype(int) @ ok2.T < min_common] = np.nan
    return dist, np.angle(dot_product)


def distance_matrix_freq(f1, f2):
    """Distance between all pairs of frequencies."""
    return abs(f1[:, None] - f2[None, :])


def min_samples_for(n_windows, min_frac=0.3, minimum=2):
    """DBSCAN min_samples for clustering estimates from n_windows windows: a mode is kept when it is
    found in at least a fraction min_frac of the windows."""
    return max(minimum, int(np.ceil(min_frac * n_windows)))


def dbscan(dist, eps, min_samples):
    """Cluster labels (-1: noise) of DBSCAN on a precomputed distance matrix, as scikit-learn's.

    A point's neighbourhood is every point within eps of it (distance <= eps), itself included; a
    point is core when its neighbourhood has at least min_samples points. Clusters are grown from the
    core points in index order, and a border point (in the neighbourhood of a core point, not core
    itself) belongs to the first cluster that reaches it, so the labels are scikit-learn's.
    """
    n = len(dist)
    neighbours = [np.flatnonzero(row <= eps) for row in dist]
    core = np.array([len(nb) >= min_samples for nb in neighbours], dtype=bool)
    labels = np.full(n, -1)
    label = 0
    for i in range(n):
        if labels[i] != -1 or not core[i]:
            continue
        labels[i] = label
        stack = [i]
        while stack:
            for j in neighbours[stack.pop()]:
                if labels[j] == -1:
                    labels[j] = label
                    if core[j]:
                        stack.append(j)
        label += 1
    return labels


# --- the mode bank (modeaveraging.mode_bank) -------------------------------------------------------


@dataclass
class Mode:
    id: int
    freq: float  # Median over the cluster [Hz]
    damping: float  # Median of the latest n_damping estimates in the cluster [ratio]
    mode_shape: np.ndarray  # Largest entry has magnitude 1. NaN for channels never estimated.
    members: set = field(repr=False)  # Ids of the estimates in the cluster at the latest update where it was active
    first_seen: float
    last_seen: float
    active: bool = True  # In the current clustering. A dormant mode (False) keeps its latest values.
    tentative: bool = False  # Found only by the short clustering, not yet by the clustering of the horizon
    missed: int = 0  # Number of updates since the mode was last found


class OnlineModeBank:
    """Mode bank updated from N4SID window estimates, one window at a time.

    At each update, the estimates of the new window are added, estimates older than the horizon are
    dropped, and all estimates in the horizon are clustered again with DBSCAN. Only the rows of the
    distance matrix for the new estimates are computed. Clusters are matched to the modes of the
    previous update by the estimates they have in common, so that each mode keeps its id.

    A mode needs estimates from min_frac of the windows in the horizon to be found, which takes long. To
    find new modes sooner, the estimates that are noise in this clustering, and are from the latest
    short_horizon, are clustered again with short_eps and short_min_frac. A cluster found this way is a
    tentative mode. It is confirmed when the clustering of the horizon finds it, and removed when
    neither clustering has found it in the updates a short_horizon holds. A short cluster within eps of
    an active mode is left as noise, so that estimates just outside an existing cluster don't become a
    duplicate of it.

    A large oscillation should be found sooner still, since it can soon raise an alarm. The estimates
    that are still noise, are from the latest short_horizon, and have an N4SID amplitude of at least
    strong_amplitude are clustered a third time, with short_eps and strong_min_samples. A cluster
    found this way is also a tentative mode.

    Args:
        n_channels: Number of measurement channels
        window_step: Time between N4SID windows [s]
        horizon: Length of the history that is clustered [s]
        eps: DBSCAN eps, on the distance mode shape distance + freq_weight*frequency distance [Hz].
        freq_weight: Weight of the frequency distance [1/Hz].
        min_frac: A cluster must contain estimates from at least this fraction of the windows that a
            full horizon holds (horizon/window_step).
        band: Frequency band of the estimates that are kept [Hz]
        n_damping: The damping of a mode is the median of its latest n_damping estimates
        short_horizon: Length of the history of the short clustering [s]. None: no short clustering.
        short_eps: DBSCAN eps of the short clustering
        short_min_frac: A short cluster must contain estimates from at least this fraction of the
            windows in short_horizon.
        strong_amplitude: Smallest N4SID amplitude of the estimates in the third clustering [measurement
            units]. None: no third clustering.
        strong_min_samples: A strong cluster must contain estimates from at least this number of windows
        max_dormant: A confirmed mode that has not been found for longer than this [s] is removed. None:
            never (as in modeaveraging, where a confirmed mode is never removed).
    """

    def __init__(self, n_channels, window_step, horizon=120.0, eps=0.2, freq_weight=np.pi, min_frac=0.3,
                 band=(0.1, 2.0), n_damping=5, short_horizon=15.0, short_eps=0.15, short_min_frac=0.7,
                 strong_amplitude=0.5, strong_min_samples=4, max_dormant=None):  # fmt: skip
        self.horizon = horizon
        self.min_frac = min_frac
        self.min_samples = min_samples_for(round(horizon / window_step), min_frac)
        self.short_horizon = short_horizon
        self.short_eps = short_eps
        self.short_min_frac = short_min_frac
        if short_horizon is not None:
            self._short_windows = round(short_horizon / window_step)
            self.short_min_samples = min_samples_for(self._short_windows, short_min_frac)
        self.strong_amplitude = strong_amplitude
        self.strong_min_samples = strong_min_samples
        self.eps = eps
        self.freq_weight = freq_weight
        self.band = band
        self.n_damping = n_damping
        self.max_dormant = max_dormant

        # Estimates in the horizon
        self.est_id = np.empty(0, dtype=int)
        self.est_t = np.empty(0)
        self.eigs = np.empty(0, dtype=complex)
        self.mode_shapes = np.empty((0, n_channels), dtype=complex)
        self.amplitudes = np.empty(0)
        self.labels = np.empty(0, dtype=int)  # Mode id of each estimate, -1 for noise
        self.dist = np.empty((0, 0))
        self.angle = np.empty((0, 0))  # angle[i, j]: rotation of estimate j that aligns it with estimate i

        self.modes: dict[int, Mode] = {}
        self._n_estimates = 0
        self._n_modes = 0  # Tentative modes are removed, so ids can't be taken from len(self.modes)

    def update(self, t, eigs, mode_shapes, amplitudes=None):
        """Add the estimates of one N4SID window, and update the mode bank.

        Args:
            t: End time of the window [s]
            eigs: Continuous-time eigenvalues of the window
            mode_shapes: Mode shapes (n_eigs x n_channels), NaN for missing channels
            amplitudes: N4SID amplitude of each eigenvalue. None: no third clustering for these estimates.

        Returns:
            List of (event, mode id), with event "new", "tentative" (a new tentative mode), "confirmed",
            "revived", "dormant" or "removed" (a tentative mode not found in the updates a short_horizon
            holds)
        """
        freq = eigs.imag / (2 * np.pi)
        keep = (freq > self.band[0]) & (freq < self.band[1])  # Positive frequencies only
        amplitudes = np.full(len(eigs), np.nan) if amplitudes is None else np.asarray(amplitudes)
        self._add(t, eigs[keep], mode_shapes[keep], amplitudes[keep])
        self._forget(t - self.horizon)

        if len(self.eigs) >= self.min_samples:
            labels = dbscan(self.dist, self.eps, self.min_samples)
        else:
            labels = np.full(len(self.eigs), -1)
        clusters = [np.flatnonzero(labels == i_cl) for i_cl in range(labels.max(initial=-1) + 1)]
        short = [False] * len(clusters)

        if self.short_horizon is not None:
            recent = self.est_t > t - self.short_horizon
            for cluster in self._recluster(np.flatnonzero((labels == -1) & recent), self.short_min_samples):
                clusters.append(cluster)
                short.append(True)
                labels[cluster] = -2  # Not noise for the third clustering
        if self.short_horizon is not None and self.strong_amplitude is not None:
            with np.errstate(invalid="ignore"):  # A NaN amplitude is not strong
                strong = self.amplitudes >= self.strong_amplitude
            idx = np.flatnonzero((labels == -1) & recent & strong)
            for cluster in self._recluster(idx, self.strong_min_samples):
                clusters.append(cluster)
                short.append(True)
        return self._match(t, clusters, short)

    def _recluster(self, idx, min_windows):
        """Clusters of the estimates idx with short_eps that have estimates from at least min_windows
        windows."""
        if len(idx) < min_windows:
            return []
        labels = dbscan(self.dist[np.ix_(idx, idx)], self.short_eps, min_windows)
        clusters = [idx[labels == i_cl] for i_cl in range(labels.max(initial=-1) + 1)]
        return [cluster for cluster in clusters if len(np.unique(self.est_t[cluster])) >= min_windows]

    @property
    def active_modes(self):
        return [mode for mode in self.modes.values() if mode.active]

    def _add(self, t, eigs, mode_shapes, amplitudes):
        if len(eigs) == 0:
            return
        n_old = len(self.eigs)
        all_eigs = np.concatenate([self.eigs, eigs])
        dist_ms, angle = distance_matrix_vec(mode_shapes, np.concatenate([self.mode_shapes, mode_shapes]))
        dist = dist_ms + self.freq_weight * distance_matrix_freq(eigs.imag, all_eigs.imag) / (2 * np.pi)
        dist[np.isnan(dist)] = 2  # Too few channels in common to compare
        # Both matrices get the new estimates as rows and columns. The angle is antisymmetric.
        self.dist = np.block([[self.dist, dist[:, :n_old].T], [dist]])
        self.angle = np.block([[self.angle, -angle[:, :n_old].T], [angle]])

        self.est_id = np.concatenate([self.est_id, self._n_estimates + np.arange(len(eigs))])
        self._n_estimates += len(eigs)
        self.est_t = np.concatenate([self.est_t, np.full(len(eigs), t)])
        self.eigs = all_eigs
        self.mode_shapes = np.concatenate([self.mode_shapes, mode_shapes])
        self.amplitudes = np.concatenate([self.amplitudes, amplitudes])
        self.labels = np.concatenate([self.labels, np.full(len(eigs), -1)])

    def _forget(self, t_min):
        keep = self.est_t > t_min
        if keep.all():
            return
        self.est_id, self.est_t, self.eigs = self.est_id[keep], self.est_t[keep], self.eigs[keep]
        self.mode_shapes, self.amplitudes, self.labels = self.mode_shapes[keep], self.amplitudes[keep], self.labels[keep]
        self.dist, self.angle = self.dist[np.ix_(keep, keep)], self.angle[np.ix_(keep, keep)]

    def _match(self, t, clusters, short):
        """Give each cluster the id of the mode it has most estimates in common with. A short cluster
        can only take the id of a tentative mode this way. Clusters with no estimates in common with any
        mode get the id of the closest unmatched mode within eps (a mode that comes back after being
        dormant), or a new id. A short cluster within eps of a matched mode is left as noise."""
        member_ids = [set(self.est_id[idx]) for idx in clusters]

        overlaps = sorted(
            ((len(ids & mode.members), i_cl, mode.id)
             for i_cl, ids in enumerate(member_ids) for mode in self.modes.values()
             if not short[i_cl] or mode.tentative),
            reverse=True,
        )  # fmt: skip
        assigned = {}  # Cluster index -> mode id
        for overlap, i_cl, mode_id in overlaps:
            if overlap > 0 and i_cl not in assigned and mode_id not in assigned.values():
                assigned[i_cl] = mode_id

        changes = []
        # The short clusters come last, so they are compared with all matched clusters of the horizon
        for i_cl, idx in enumerate(clusters):
            if i_cl in assigned:
                continue
            freq, damping, mode_shape = self._summary(idx)
            if short[i_cl] and any(
                self._distance(freq, mode_shape, self.modes[mode_id]) < self.eps for mode_id in assigned.values()
            ):
                continue
            unmatched = [mode for mode in self.modes.values() if mode.id not in assigned.values()]
            dists = [self._distance(freq, mode_shape, mode) for mode in unmatched]
            if dists and min(dists) < self.eps:
                assigned[i_cl] = unmatched[int(np.argmin(dists))].id
            else:
                mode_id = self._n_modes
                self._n_modes += 1
                self.modes[mode_id] = Mode(mode_id, freq, damping, mode_shape, set(), t, t, tentative=short[i_cl])
                assigned[i_cl] = mode_id
                changes.append(("tentative" if short[i_cl] else "new", mode_id))

        self.labels = np.full(len(self.eigs), -1)
        for i_cl, mode_id in assigned.items():
            mode = self.modes[mode_id]
            if not mode.active:
                changes.append(("revived", mode_id))
            if mode.tentative and not short[i_cl]:
                mode.tentative = False
                changes.append(("confirmed", mode_id))
            mode.freq, mode.damping, mode.mode_shape = self._summary(clusters[i_cl], mode.mode_shape)
            mode.members, mode.last_seen, mode.active, mode.missed = member_ids[i_cl], t, True, 0
            self.labels[clusters[i_cl]] = mode_id
        for mode in list(self.modes.values()):
            if mode.id in assigned.values():
                continue
            mode.missed += 1
            if mode.active:
                mode.active = False
                changes.append(("dormant", mode.id))
            # A tentative mode is kept for the number of updates a short_horizon holds after it was last
            # found, counted in updates, not time, so that it is not removed while there are no windows.
            if mode.tentative and mode.missed > self._short_windows:
                del self.modes[mode.id]
                changes.append(("removed", mode.id))
            elif self.max_dormant is not None and t - mode.last_seen > self.max_dormant:
                del self.modes[mode.id]  # A server runs for weeks: the bank must not grow for ever
                changes.append(("removed", mode.id))
        return changes

    def _summary(self, idx, prev_mode_shape=None):
        """Frequency, damping and mode shape of the cluster with estimates idx.

        The mode shape is rotated to align with prev_mode_shape, so that the phase of the mode (and its
        phasor in the excitation Kalman filter) is continuous between updates. Without it, the largest
        entry is made real and positive."""
        eigs = self.eigs[idx]
        latest = idx[np.argsort(self.est_t[idx], kind="stable")[-self.n_damping :]]
        damping = np.median(-self.eigs[latest].real / abs(self.eigs[latest]))
        freq = np.median(eigs.imag) / (2 * np.pi)

        ms = self.mode_shapes[idx]
        ref = idx[np.argmax(np.sum(~np.isnan(ms), axis=1))]  # Phase reference: the member with most channels
        ms = ms * np.exp(1j * self.angle[ref, idx])[:, None]
        ms /= np.nanmax(abs(ms), axis=1)[:, None]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)  # Channels missing from all members stay NaN
            ms = np.nanmean(ms, axis=0)
        ms /= np.nanmax(abs(ms))
        if prev_mode_shape is not None:
            ms *= np.exp(-1j * np.angle(np.nansum(ms * np.conj(prev_mode_shape))))
        else:
            ms *= np.exp(-1j * np.angle(ms[np.nanargmax(abs(ms))]))
        return freq, damping, ms

    def _distance(self, freq, mode_shape, mode):
        """Distance between a cluster summary and a mode, on the same scale as the clustering."""
        dist_ms, _ = distance_matrix_vec(mode_shape[None], mode.mode_shape[None])
        dist = dist_ms[0, 0] + self.freq_weight * abs(freq - mode.freq)
        return 2 if np.isnan(dist) else dist


# --- the excitation Kalman filter (PhasorPOD_mod, ExcitationTracker) ------------------------------


class KalmanFilter:
    """filterpy's linear Kalman filter as PhasorPOD_mod uses it: identity transition, no input."""

    def __init__(self, n_states, n_meas):
        self.x = np.zeros((n_states, 1))
        self.P = np.eye(n_states)
        self.Q = np.eye(n_states)
        self.R = np.eye(n_meas)

    def predict(self):
        self.P = self.P + self.Q

    def update(self, z, R, H):
        y = z - H @ self.x
        PHT = self.P @ H.T
        S = H @ PHT + R
        K = PHT @ np.linalg.inv(S)
        self.x = self.x + K @ y
        I_KH = np.eye(len(self.x)) - K @ H
        self.P = I_KH @ self.P @ I_KH.T + K @ R @ K.T  # Joseph form, as filterpy


class PhasorFilter:
    """PhasorPOD_mod: a Kalman filter of each channel's average and each mode's phasor z = D + jQ.

    Each channel is modelled as its average plus Re(z * phi * exp(j omega t)) for each mode, with
    the mode's frequency omega and mode shape phi. Channels with an unknown mode shape entry for any
    mode are left out of the update, since oscillations they see from that mode would leak into the
    other modes."""

    def __init__(self, freq, dt, mode_shapes, y0=0, k_cutoff=0.2, k_cov=1):
        self.freq = np.asarray(freq)
        self.dt = dt
        # The noise levels are set from the first mode's frequency, as PhasorPOD_0's
        self.Q_0 = 80 * (dt * self.freq[0] * k_cutoff) ** 2 * k_cov
        self.P_0 = 1e4 * dt * self.freq[0] * k_cutoff * k_cov
        self.excluded_channels = np.any(np.isnan(mode_shapes), axis=0)
        self.mode_shapes = np.where(np.isnan(mode_shapes), 0, mode_shapes)
        self.n_meas = self.mode_shapes.shape[1]
        self.n_modes = len(self.freq)
        self.n_states = self.n_meas + 2 * self.n_modes
        self.avg_idx = slice(0, self.n_meas)
        self.D_idx = slice(self.n_meas, self.n_meas + self.n_modes)
        self.Q_idx = slice(self.n_meas + self.n_modes, self.n_meas + 2 * self.n_modes)

        self.kf = KalmanFilter(self.n_states, self.n_meas)
        self.kf.Q *= self.Q_0
        self.kf.P *= self.P_0
        self.kf.R *= k_cov
        self.kf.x[self.avg_idx, 0] = y0
        self._amp = abs(self.mode_shapes).T  # n_meas x n_modes
        self._phase = np.angle(self.mode_shapes).T

    def H_mat(self, t):
        arg = 2 * np.pi * self.freq[None, :] * t + self._phase
        return np.hstack([np.eye(self.n_meas), self._amp * np.cos(arg), -self._amp * np.sin(arg)])

    def predict(self, t):
        self.kf.predict()

    def update(self, t, y):
        """Update with one frame (shape (n_meas, 1)), using only the channels that have a measurement
        (not NaN) and are not excluded because of unknown mode shape entries."""
        obs = ~np.isnan(y[:, 0]) & ~self.excluded_channels
        if not obs.any():
            return
        H = self.H_mat(t)
        if obs.all():
            return self.kf.update(y, self.kf.R, H)
        self.kf.update(y[obs], self.kf.R[np.ix_(obs, obs)], H[obs])


class ExcitationTracker:
    """Excitation Kalman filter (PhasorFilter) for a changing set of modes.

    When the modes change, the filter is rebuilt for the new modes. The state of each mode that was
    already in the filter is carried over, mapped to the new frequency and mode shape so that the
    oscillation it describes stays the same:

        z_new = z_old * exp(1j*(omega_old - omega_new)*t) * (phi_new^H phi_old)/(phi_new^H phi_new)

    The covariance is mapped the same way. New modes start from zero with the filter's initial
    covariance.
    """

    def __init__(self, dt, y0, **pod_kwargs):
        self.dt = dt
        self.y0 = y0
        self.pod_kwargs = pod_kwargs
        self.pod = None
        self.mode_ids = []

    def set_modes(self, t, modes):
        modes = sorted(modes, key=lambda mode: mode.id)
        old = self.pod
        if old is not None:
            self.y0 = old.kf.x[old.avg_idx, 0].copy()
        if not modes:
            self.pod, self.mode_ids = None, []
            return
        new = PhasorFilter(
            np.array([m.freq for m in modes]), self.dt,
            mode_shapes=np.array([m.mode_shape for m in modes]), y0=self.y0, **self.pod_kwargs,
        )  # fmt: skip
        if old is not None:
            T = np.zeros((new.n_states, old.n_states))
            T[new.avg_idx, old.avg_idx] = np.eye(new.n_meas)
            keep = np.zeros(new.n_states, dtype=bool)
            keep[new.avg_idx] = True
            for i_new, mode in enumerate(modes):
                if mode.id not in self.mode_ids:
                    continue
                i_old = self.mode_ids.index(mode.id)
                phi_old, phi_new = old.mode_shapes[i_old], new.mode_shapes[i_new]
                c = np.exp(2j * np.pi * (old.freq[i_old] - new.freq[i_new]) * t) * (
                    np.vdot(phi_new, phi_old) / np.vdot(phi_new, phi_new)
                )
                rows = [new.D_idx.start + i_new, new.Q_idx.start + i_new]
                cols = [old.D_idx.start + i_old, old.Q_idx.start + i_old]
                T[np.ix_(rows, cols)] = [[c.real, -c.imag], [c.imag, c.real]]  # Complex multiplication by c
                keep[rows] = True
            x, P = T @ old.kf.x, T @ old.kf.P @ T.T
            new.kf.x[keep] = x[keep]
            new.kf.P[np.ix_(keep, keep)] = P[np.ix_(keep, keep)]
        self.pod, self.mode_ids = new, [m.id for m in modes]

    def predict(self, t):
        if self.pod is not None:
            self.pod.predict(t)

    def update(self, t, y):
        """Kalman filter update with one frame of measurements (NaN for missing channels)."""
        if self.pod is not None:
            self.pod.update(t, y[:, None])

    @property
    def z(self):
        """Phasor of each mode, as {mode id: z}."""
        if self.pod is None:
            return {}
        z = self.pod.kf.x[self.pod.D_idx, 0] + 1j * self.pod.kf.x[self.pod.Q_idx, 0]
        return dict(zip(self.mode_ids, z))


# --- alarms (modeaveraging.alarms) -----------------------------------------------------------------


class ExcitationAlarm:
    """Alarm for one mode: the mode is excited when |z| has been above excitation_on for min_duration,
    until it drops below excitation_off. The alarm level is 1 (Alert) or 2 (Emergency) when the mode
    is excited and its damping is low. The excitation thresholds are in measurement units (the scale of
    |z|)."""

    def __init__(self, damping_alert=0.05, damping_emergency=0.03, excitation_on=0.5, excitation_off=0.3,
                 min_duration=2.0):  # fmt: skip
        self.damping_alert, self.damping_emergency = damping_alert, damping_emergency
        self.excitation_on, self.excitation_off = excitation_on, excitation_off
        self.min_duration = min_duration
        self.above_since, self.excited = None, False

    def update(self, t, z_abs, damping):
        if z_abs > self.excitation_on:
            self.above_since = t if self.above_since is None else self.above_since
            self.excited = self.excited or t - self.above_since >= self.min_duration
        else:
            self.above_since = None
            self.excited = self.excited and z_abs >= self.excitation_off
        return self.excited * (int(damping < self.damping_alert) + int(damping < self.damping_emergency))
