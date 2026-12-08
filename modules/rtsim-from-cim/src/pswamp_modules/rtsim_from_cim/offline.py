# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""The live grid simulation, offline: the same frames and scans, as fast as they compute.

``OfflineSim`` builds the TOPS model of a grid exactly as the live source does (``LiveTops``, with
``engine.EXPORT``), steps it with the same ``SimEngine``, and yields what the source would publish:
a ``PmuFrame`` per frame (one column per PMU measurement of the graph, each carrying its Analog's
mRID) and, every ``scada_period`` simulated seconds, a ``ScadaScan`` (every SCADA measurement, by
mRID). No clock, no processes, no transport: a minute of the sample grid takes seconds, and a run is
repeatable. It is for scripts, notebooks and a module's tests, over the frames and scans the module
will see in the stack.

    from pswamp_core.cim import open_grid
    from pswamp_modules.rtsim_from_cim import OfflineSim

    sim = OfflineSim(open_grid("sample"))
    for message in sim.run(20.0, at={2.0: sim.trip("Alpha-Gamma 400 kV line")}):
        ...  # a PmuFrame or a ScadaScan

What it leaves out, against the live source: **protection** (the live controller clears faults and
trips overloaded lines; here nothing trips unless you trip it), edits of the graph (``CimEdits``,
``SimEvent``), and rebuilding the model mid-run. The loads' random variations are off unless asked
for (``load_noise``), as in the stack.

Set ``OPENBLAS_NUM_THREADS=1`` before numpy is first imported, as the image does: TOPS's load flow
differentiates numerically, a column at a time, and OpenBLAS threads each of those small products,
so on a grid of a few hundred buses one thread takes seconds and every core minutes.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import NamedTuple

from lazycim.sim.tops_live import LiveTops

from pswamp_core.cim import Store, model_id
from pswamp_core.util.time import utcnow
from pswamp_models.pmu import PmuFrame, PmuHeader
from pswamp_models.scada import AnalogReading, DiscreteReading, ScadaScan

from .engine import EXPORT, SimEngine
from .loads import LoadNoiseSettings, NoisyLoads, load_zones
from .pmu import pmu_frame, pmu_layout, read_measurements
from .scada import scada_layout, scada_values
from .source import STREAM_ID  # what the live source calls itself in a frame's mRID and a scan's source

__all__ = ["DT", "RATE", "OfflineSim", "Operable"]

#: As the live source (its DT and RATE settings' defaults): the integration step (simulated s) and the frames per simulated second.
DT = 0.01
RATE = 50

#: The model's row groups an event acts on: (rows' names on the engine, ids group, TOPS category,
#: TOPS model, the action that takes it out, the one that puts it back).
_GROUPS = (
    ("line_names", "lines", "lines", "Line", "disconnect", "connect"),
    ("trafo_names", "transformers", "trafos", "Trafo", "disconnect", "connect"),
    ("switch_names", "switches", "switches", "Switch", "open", "close"),
)


def _steps_per_frame(dt: float, rate: float) -> int:
    """The integration steps in one frame period, as the live source has them: a whole number, at least one."""
    if dt <= 0 or rate <= 0:
        raise ValueError(f"dt ({dt}) and rate ({rate}) must be positive")
    steps = round(1.0 / (rate * dt))
    if steps < 1 or abs(steps * rate * dt - 1.0) > 1e-6:
        raise ValueError(f"rate ({rate}) and dt ({dt}) must make a whole number of steps per frame period")
    return steps


class Operable(NamedTuple):
    """A line, transformer or switch an event can act on (``OfflineSim.operable``)."""

    name: str  # its row's name in the TOPS model
    kind: str  # "Line", "Trafo" or "Switch"
    mRID: str | None


class OfflineSim:
    """One simulation of the grid in ``repo`` (``pswamp_core.cim.open_grid``), started at steady state.

    ``dt`` and ``rate`` are the live source's; ``scada_period`` is in simulated seconds (0: no
    scans); ``start`` is the timestamp of simulated time 0 (now, when omitted); ``load_noise``, the
    loads' random variations as the live source's ``LOAD_NOISE`` settings make them (off when omitted
    or not ``enabled``; give it a ``seed`` for a repeatable run)."""

    def __init__(
        self,
        repo,
        *,
        dt: float = DT,
        rate: int = RATE,
        scada_period: float = 2.0,
        start: datetime | None = None,
        load_noise: LoadNoiseSettings | None = None,
    ) -> None:
        self._steps = _steps_per_frame(dt, rate)
        if scada_period < 0:
            raise ValueError(f"scada_period ({scada_period}) is 0 (no scans) or positive")
        self.repo = repo
        self.dt, self.rate, self.scada_period = dt, rate, scada_period
        self.start = start or utcnow()
        self.live = LiveTops.from_repo(repo, dt=dt, **EXPORT)  # reads the graph: the slow part
        #: What could not be simulated: the parts the slack bus does not reach and that have a load or a machine.
        self.left_out = {kind: rows for kind, rows in self.live.left_out.items() if rows}
        built = self.live.built
        ids = self.live.sim.ids
        #: The loads' random variations (``loads.NoisyLoads``), or ``None``: a driver of the engine, as in the live engine's process.
        self.noisy = NoisyLoads(load_noise, load_zones(repo), ids) if load_noise is not None and load_noise.enabled else None
        self.engine = SimEngine(built.model, dt=dt, events=built.events, drivers=[self.noisy] if self.noisy else [])
        measurements = read_measurements(repo)
        self._pmu = pmu_layout(measurements, self.engine, ids, rate)
        self._scada = scada_layout(measurements, self.engine, ids) if scada_period > 0 else None
        try:
            self.reference = model_id(Store.of(repo))
        except Exception:  # noqa: BLE001 (a scan says which grid it is of when it can)
            self.reference = None
        self._rows = self._index(ids)
        self._next_scan = 0.0

    @property
    def header(self) -> PmuHeader:
        """The frames' layout: one column per PMU measurement (``station``, ``measurement``, ``units``,
        ``analog``: its Analog's mRID)."""
        return self._pmu.header

    @property
    def time(self) -> float:
        """Simulated seconds so far."""
        return float(self.engine.snapshot().sim_time_s)

    # -- what can be operated --------------------------------------------------------------

    def _index(self, ids: dict) -> dict[str, tuple]:
        rows = {}
        for names, group, category, model, out, back in _GROUPS:
            mrids = ids.get(group, {})
            for name in getattr(self.engine, names):
                entry = (name, category, model, out, back, mrids.get(name))
                rows[name] = entry
                if entry[-1]:
                    rows[entry[-1]] = entry  # by mRID too
        return rows

    def operable(self) -> list[Operable]:
        """Every line, transformer and switch an event can act on: its row name in the model, kind
        and mRID (``pd.DataFrame(sim.operable())`` for a table). Pass the name or the mRID to
        ``trip`` and ``reclose``."""
        seen = set(self._rows.values())
        return [Operable(name, model, mrid) for name, _, model, _, _, mrid in sorted(seen)]

    def _event(self, what: str, back: bool) -> tuple:
        entry = self._rows.get(what)
        if entry is None:
            raise KeyError(f"{what!r} is no line, transformer or switch of the model; see OfflineSim.operable()")
        name, category, model, out, again, _ = entry
        return ("event", (category, model, name, again if back else out, {}))

    def trip(self, *what: str) -> list[tuple]:
        """The events that take these out: a line or a transformer disconnected, a switch opened.
        Apply them now (``apply``) or at a time (``run(..., at={t: events})``)."""
        return [self._event(w, back=False) for w in what]

    def reclose(self, *what: str) -> list[tuple]:
        """The events that put these back: a line or a transformer connected, a switch closed."""
        return [self._event(w, back=True) for w in what]

    def apply(self, events: list[tuple]) -> None:
        """Apply events now. Anything ``SimEngine.apply`` takes goes: TOPS events, and inputs set on a
        model (``("input", (category, model, input, value, index))``, e.g. a load's power)."""
        for event in events:
            self.engine.apply(event)

    # -- running ---------------------------------------------------------------------------

    def run(self, seconds: float, at: dict[float, list[tuple]] | None = None) -> Iterator[PmuFrame | ScadaScan]:
        """``seconds`` more of the simulation, frame by frame. Yields each ``PmuFrame`` and, every
        ``scada_period`` s, a ``ScadaScan`` right after its frame (the first with the first frame, as
        the live source has it), in time order. Call again to go on from where it stopped.

        ``at`` maps a simulated time, counted from the start of the simulation (not of this call),
        to events: each is applied before the first frame's steps at or after its time, as the live
        source applies what it was sent for later (``("at", t, events)``). One past the end of this
        call is kept for the next, and one already past is applied at once."""
        for t, events in sorted((at or {}).items()):
            self.apply([("at", t, events)])
        half = self._steps * self.dt / 2
        snapshot = self.engine.snapshot()
        end = snapshot.sim_time_s + seconds - half
        while snapshot.sim_time_s < end:  # as process._run, less the pacing and the steering
            self.apply(self.engine.due())  # what was sent for later (("at", t, messages)) and is due now
            snapshot = self.engine.step(self._steps)
            yield pmu_frame(self._pmu, snapshot, self._stamp(snapshot.sim_time_s), STREAM_ID)
            if self._scada is not None and snapshot.sim_time_s >= self._next_scan - 1e-9:
                yield self._scan(snapshot.sim_time_s)
                self._next_scan = max(self._next_scan + self.scada_period, snapshot.sim_time_s + 0.5 * self.scada_period)

    def _stamp(self, sim_time: float) -> datetime:
        return self.start + timedelta(seconds=sim_time)

    def _scan(self, sim_time: float) -> ScadaScan:
        analogs, discretes = scada_values(self._scada, self.engine.flows())
        return ScadaScan(
            timestamp=self._stamp(sim_time),
            source=STREAM_ID,
            sim_time=sim_time,
            cimReferenceId=self.reference,
            analogs=[AnalogReading(mRID=mrid, value=value) for mrid, value in analogs],
            discretes=[DiscreteReading(mRID=mrid, value=value) for mrid, value in discretes],
        )
