# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""Ornstein-Uhlenbeck processes: random deviations that return to 0 with a correlation time, for
loads that wander around their set-point.

Ported from livegridtwin (``livegridtwin/noise.py``), the prototype of a TOPS simulation that
follows the real grid, which is to become part of p-SWAMP: the same classes, arguments and defaults,
so that the two draw the same noise and can become one. Change both together.
"""

from __future__ import annotations

import numpy as np

__all__ = ["LoadNoise", "OrnsteinUhlenbeck"]


class OrnsteinUhlenbeck:
    """``n`` independent Ornstein-Uhlenbeck processes with correlation time ``tau`` (s) and standard
    deviation ``sigma`` (stationary), started from 0, or from their stationary distribution if
    ``stationary``. ``step(dt)`` updates them exactly, so the statistics do not depend on the step."""

    def __init__(self, n: int, tau: float, sigma: float, rng: np.random.Generator, stationary: bool = False) -> None:
        self.tau = float(tau)
        self.sigma = np.broadcast_to(np.asarray(sigma, dtype=float), (n,)).copy()
        self.rng = rng
        self.x = self.sigma * rng.standard_normal(n) if stationary else np.zeros(n)

    def step(self, dt: float) -> np.ndarray:
        a = np.exp(-dt / self.tau)
        self.x = a * self.x + self.sigma * np.sqrt(1 - a**2) * self.rng.standard_normal(len(self.x))
        return self.x


class LoadNoise:
    """Relative deviations of loads from their set-point: a slow one shared by the loads of each zone,
    a slow one of each load and a fast one of each load, each an Ornstein-Uhlenbeck process given as
    ``(tau s, sigma)``. ``zones`` gives the zone of each load; ``step(dt)`` returns the deviation of
    each load (e.g. 0.01 for 1 % above its set-point)."""

    def __init__(
        self,
        zones,
        rng: np.random.Generator,
        zone_slow: tuple[float, float] = (600.0, 0.01),
        slow: tuple[float, float] = (600.0, 0.01),
        fast: tuple[float, float] = (10.0, 0.003),
    ) -> None:
        zones = np.asarray(zones, dtype=object)
        self.names, self.zone_idx = np.unique(zones.astype(str), return_inverse=True)
        n = len(zones)
        self.zone_slow = OrnsteinUhlenbeck(len(self.names), *zone_slow, rng)
        self.slow = OrnsteinUhlenbeck(n, *slow, rng)
        self.fast = OrnsteinUhlenbeck(n, *fast, rng)

    def step(self, dt: float) -> np.ndarray:
        return self.zone_slow.step(dt)[self.zone_idx] + self.slow.step(dt) + self.fast.step(dt)
