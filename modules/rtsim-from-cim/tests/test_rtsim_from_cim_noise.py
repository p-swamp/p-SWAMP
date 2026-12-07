"""The Ornstein-Uhlenbeck processes the loads wander by: exact in any step, reproducible, and a zone's
part shared by its loads. Ported with ``noise.py`` from livegridtwin's ``tests/test_noise.py``."""

from __future__ import annotations

import numpy as np
import pytest

from pswamp_modules.rtsim_from_cim.noise import LoadNoise, OrnsteinUhlenbeck


def test_starts_from_zero_and_is_reproducible():
    a = OrnsteinUhlenbeck(3, tau=10.0, sigma=0.1, rng=np.random.default_rng(1))
    b = OrnsteinUhlenbeck(3, tau=10.0, sigma=0.1, rng=np.random.default_rng(1))
    assert (a.x == 0).all()
    np.testing.assert_array_equal(a.step(1.0), b.step(1.0))


def test_stationary_statistics():
    n, tau, sigma, dt = 200_000, 10.0, 0.02, 3.0
    ou = OrnsteinUhlenbeck(n, tau, sigma, np.random.default_rng(2), stationary=True)
    x0 = ou.x.copy()
    x1 = ou.step(dt)
    assert x1.std() == pytest.approx(sigma, rel=0.01)
    assert np.corrcoef(x0, x1)[0, 1] == pytest.approx(np.exp(-dt / tau), abs=0.01)


def test_independent_of_step():
    # From 0, the variance after T is sigma^2 (1 - exp(-2 T / tau)), in one step or many
    n, tau, sigma, t = 100_000, 10.0, 1.0, 5.0
    expected = sigma * np.sqrt(1 - np.exp(-2 * t / tau))
    one = OrnsteinUhlenbeck(n, tau, sigma, np.random.default_rng(3)).step(t)
    many = OrnsteinUhlenbeck(n, tau, sigma, np.random.default_rng(4))
    for _ in range(50):
        many.step(t / 50)
    assert one.std() == pytest.approx(expected, rel=0.01)
    assert many.x.std() == pytest.approx(expected, rel=0.01)


def test_load_noise_shares_zone_part():
    zones = ["NO 1", "NO 1", "SE 3"]
    noise = LoadNoise(zones, np.random.default_rng(5), zone_slow=(600.0, 0.01), slow=(600.0, 0.0), fast=(10.0, 0.0))
    e = noise.step(60.0)
    assert e.shape == (3,)
    assert e[0] == e[1] != e[2]  # Only the zone's part, shared by its loads


def test_no_loads_no_noise():
    assert LoadNoise([], np.random.default_rng(6)).step(1.0).shape == (0,)
