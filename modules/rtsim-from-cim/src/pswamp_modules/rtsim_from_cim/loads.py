# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""Random load variations: every load wanders around its set-point (``noise.LoadNoise``).

``NoisyLoads`` is a **driver** of the engine (``engine.SimEngine``): ``bind(ps)`` after each build of
the TOPS model, then ``update(sim)`` after each frame, with ``sim`` the TOPS simulator (``sim.ps`` the
model, ``sim.sol`` the solver). That is livegridtwin's ``Twin.update(sim)``, so that the twin (loads
and production following a schedule, a secondary control) can drive the engine the same way later.

Every ``every`` seconds of simulated time it sets each load's power to its set-point times
``1 + e``, at constant power factor, ``e`` the load's deviation (``LoadNoise``: a slow part shared by
its zone, a slow part and a fast part of its own). A load's set-point is its power in the model as
built, moved by each ``set_power`` the controller sends (a load step, an edit of the graph):
``set_power`` gives what to apply instead, the new set-point with the load's present deviation.

A zone is the load's ``SubLoadArea`` in the graph (``load_zones``: a bidding zone in Nordic44, NO1 to
FI1); the loads in none share one zone. The deviations start from 0 at each build, so a model built
again (a reset) starts at its load flow, and the random numbers run on, so a reset does not repeat
the last run. Nothing of it is said to the graph: as a load step, it is the simulation's alone, seen
in the frames and the SCADA scans.

The noise is "honest": nothing pulls the frequency back but the grid's own governors. A grid with
none (the sample grid, stock Nordic44) drifts away from 50 Hz with it, which the engine's process
says (``EngineProcess``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from .noise import LoadNoise

if TYPE_CHECKING:
    from lazycim import CIMRepository

__all__ = ["NO_ZONE", "LoadNoiseSettings", "NoisyLoads", "load_zones", "parse_component"]

#: The zone of the loads in no ``SubLoadArea``.
NO_ZONE = ""


@dataclass(frozen=True)
class LoadNoiseSettings:
    """How the loads wander: ``zone``, ``slow`` and ``fast`` are ``(tau s, sigma)`` of the three parts
    of ``LoadNoise`` (sigma relative to the set-point: 0.01 is 1 %); the loads are set every ``every``
    seconds of simulated time; ``seed`` makes the run repeatable (``None``: a random one)."""

    enabled: bool = False
    zone: tuple[float, float] = (600.0, 0.01)
    slow: tuple[float, float] = (600.0, 0.01)
    fast: tuple[float, float] = (10.0, 0.003)
    every: float = 1.0
    seed: int | None = None

    def __post_init__(self) -> None:
        for part in ("zone", "slow", "fast"):
            tau, sigma = getattr(self, part)
            if tau <= 0 or sigma < 0:
                raise ValueError(f"the load noise's {part} part needs tau > 0 and sigma >= 0, not {tau}:{sigma}")
        if self.every <= 0:
            raise ValueError(f"the load noise's period ({self.every}) must be positive")


def parse_component(name: str, raw: str) -> tuple[float, float]:
    """``"tau:sigma"`` (``"600:0.01"``) as two floats; ``ValueError`` naming the setting otherwise."""
    try:
        tau, sigma = (float(part) for part in raw.split(":"))
    except ValueError as error:
        raise ValueError(f"{name} is tau:sigma, seconds and a fraction (600:0.01), not {raw!r}") from error
    return tau, sigma


def load_zones(repo: CIMRepository) -> dict[str, str]:
    """The zone of each load of the graph, ``{EnergyConsumer mRID: SubLoadArea name}``; a load in none
    is left out. One query."""
    from lazycim import F, L

    table = repo.query(L.EnergyConsumer).to_dataframe(mrid=F.mRID, zone=F.LoadGroup.SubLoadArea.name)
    return {
        mrid: zone
        for mrid, zone in zip(table.get("mrid", ()), table.get("zone", ()), strict=True)
        if isinstance(mrid, str) and isinstance(zone, str) and zone
    }


class NoisyLoads:
    """The loads of a TOPS model wandering as ``settings`` says (see the module). ``zones`` is
    ``load_zones``; ``ids`` the export's ids (``ids["loads"]``: each load's row name to its mRID),
    which a model built again adds to (``add_ids``)."""

    def __init__(self, settings: LoadNoiseSettings, zones: dict[str, str], ids: dict[str, Any]) -> None:
        self.settings = settings
        self.zones = dict(zones)
        self.mrids: dict[str, str] = dict(ids.get("loads", {}))
        self.rng = np.random.default_rng(settings.seed)
        self._model = None
        self.names: list[str] = []
        #: Each load's set-point, MW and Mvar, in the model's order.
        self.p0 = self.q0 = np.zeros(0)
        #: The loads whose bus is in the system: those that can be set.
        self._live = np.zeros(0, dtype=int)
        self.noise = LoadNoise([], self.rng)
        self.deviation = np.zeros(0)
        self._next, self._last = 0.0, None

    def add_ids(self, ids: dict[str, Any]) -> None:
        """Know the loads of a model about to be built again (``ids`` of the new export)."""
        self.mrids.update(ids.get("loads", {}))

    def bind(self, ps) -> None:
        """Take the loads of ``ps`` (after ``init_dyn_sim``), their set-points as they are, and start the
        deviations over from 0."""
        model = ps.dyn_mdls_dict.get("loads", {}).get("Load")
        self._model = model
        if model is None:
            self.names, self.p0, self.q0, self._live = [], np.zeros(0), np.zeros(0), np.zeros(0, dtype=int)
        else:
            self.names = [str(name) for name in model.par["name"]]
            self.p0 = np.asarray(model.par["P"], dtype=float).copy()
            self.q0 = np.asarray(model.par["Q"], dtype=float).copy()
            self._live = np.flatnonzero(np.asarray(model.bus_idx_red["terminal"]) >= 0)
        zones = [self.zones.get(self.mrids.get(name, ""), NO_ZONE) for name in self.names]
        s = self.settings
        self.noise = LoadNoise(zones, self.rng, zone_slow=s.zone, slow=s.slow, fast=s.fast)
        self.deviation = np.zeros(len(self.names))
        self._next, self._last = 0.0, None

    @property
    def zone_names(self) -> list[str]:
        """The zones of the loads bound, ``NO_ZONE`` for those in none."""
        return [str(name) for name in self.noise.names]

    def update(self, sim) -> None:
        """Move the loads, once every ``every`` seconds of the build's clock (``sim.sol.t``)."""
        t = float(sim.sol.t)
        if self._model is None or t + 1e-9 < self._next:
            return
        every = self.settings.every
        dt = every if self._last is None else t - self._last
        self._last = t
        self._next += every
        self.deviation = self.noise.step(dt)
        p, q = self.p0 * (1 + self.deviation), self.q0 * (1 + self.deviation)
        for k in self._live:
            sim.ps.apply_event("loads", "Load", self.names[k], "set_power", P=float(p[k]), Q=float(q[k]))

    def set_power(self, name: str, kwargs: dict[str, Any]) -> dict[str, Any]:
        """A ``set_power`` of load ``name`` the controller sent: its new set-point (``P``, ``Q``; one
        left out stays), and what to apply for it, the set-point with the load's present deviation.
        A load not bound is passed through as it is."""
        if name not in self.names:
            return kwargs
        k = self.names.index(name)
        e = float(self.deviation[k])
        out = dict(kwargs)
        if kwargs.get("P") is not None:
            self.p0[k] = float(kwargs["P"])
            out["P"] = self.p0[k] * (1 + e)
        if kwargs.get("Q") is not None:
            self.q0[k] = float(kwargs["Q"])
            out["Q"] = self.q0[k] * (1 + e)
        return out
