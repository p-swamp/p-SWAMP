# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""A scenario: events at set times on the simulation's clock, listed as TOPS lists them.

A Python file (the source's ``EVENTS`` setting) holds ``EVENTS``, a table as TOPS's
``tops.simulator.EventSchedule`` reads it: a header row, then one row per event:

    EVENTS = [
        ["t", "category", "model", "unit", "action", "kwargs"],
        [10.0, "lines", "Line", "Alpha-Beta 400 kV line", "disconnect", None],
        [10.0, "buses", "", "Beta CN B1", "short_circuit", {"y": 1e6}],
        [10.1, "buses", "", "Beta CN B1", "clear_short_circuit", None],
        [20.0, "loads", "Load", "Gamma load LC", "set_power", {"P": 900.0}],
    ]

``t`` is seconds from the start of the simulation (or from its last reset); a unit is the model's row
name, which LazyCIM's export takes from the CIM object's name. ``kwargs`` is optional. The events are
disturbances, as the commands that do the same are (``KINDS``): the graph never hears of them. Each is
announced as a ``SimEvent`` of cause ``scenario``.

``LOOP``, optional, runs the scenario over and over: that many seconds after it started, the simulation
is reset (as by ``ResetSimulationCommand``) and the scenario starts over. Every event comes before it.
"""

from __future__ import annotations

import importlib.util
import inspect
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tops.simulator import EventSchedule

__all__ = ["COMPONENTS", "KINDS", "Event", "Scenario", "check_events", "read_scenario"]

#: ``(t, category, model, unit, action, kwargs)``: ``t`` from the start of the scenario.
Event = tuple[float, str, str, str, str, dict[str, Any]]

#: What a scenario can do, ``(category, action)``, and the ``SimEvent`` kind it is announced as. A
#: switch is not among them: it is an operation, which the graph must hear of, so a command's.
KINDS: dict[tuple[str, str], str] = {
    ("lines", "disconnect"): "trip",
    ("lines", "connect"): "reconnect",
    ("trafos", "disconnect"): "trip",
    ("trafos", "connect"): "reconnect",
    ("buses", "short_circuit"): "short_circuit",
    ("buses", "clear_short_circuit"): "clear_short_circuit",
    ("loads", "set_power"): "load_step",
}

#: Where the export's ids (``LiveTops.sim.ids``) map a category's row names to mRIDs.
COMPONENTS = {"lines": "lines", "trafos": "transformers", "buses": "buses", "loads": "loads"}

#: What a ``KeyError``'s message is quoted in.
QUOTES = "'\""


@dataclass(frozen=True)
class Scenario:
    """Events at set times from the start, and how long a round of them lasts, when they loop."""

    #: In time order.
    events: list[Event] = field(default_factory=list)
    #: Seconds from the start to the reset that starts the scenario over; ``None``: it runs once.
    loop: float | None = None


def read_scenario(path: Path) -> Scenario:
    """The scenario in the file at ``path``: its ``EVENTS``, in time order, and its ``LOOP``. Raises
    ``ValueError`` when there are no events, they are not a table of ``t, category, model, unit,
    action`` (and ``kwargs``), or ``LOOP`` is not a time after every event."""
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"the events file {path} is not a file")
    spec = importlib.util.spec_from_file_location(f"pswamp_rtsim_events_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    table = getattr(module, "EVENTS", None)
    if table is None:
        raise ValueError(f"the events file {path} has no EVENTS")
    schedule = EventSchedule(table)
    if any(len(event) != 5 for event in schedule.events):
        raise ValueError(f"the events in {path} name each event by category, model, unit and action")
    events = [(float(t), c, m, u, a, kwargs) for (t, c, m, u, a), kwargs in zip(schedule.events, schedule.kwargs)]
    loop = getattr(module, "LOOP", None)
    if loop is not None:
        if not isinstance(loop, int | float) or isinstance(loop, bool) or loop <= 0:
            raise ValueError(f"LOOP in {path} is a number of seconds, more than 0, not {loop!r}")
        if events and events[-1][0] >= loop:
            raise ValueError(f"LOOP in {path} ({loop:g} s) must come after the last event (t = {events[-1][0]:g} s)")
        loop = float(loop)
    return Scenario(events, loop)


def check_events(events: list[Event], ps: Any, ids: dict[str, Any]) -> None:
    """Raise ``ValueError`` naming the first event that cannot be applied to ``ps``, the system as
    built: an action a scenario does not do, a unit it does not have, or arguments the action does not
    take."""
    for t, category, model, unit, action, kwargs in events:
        where = f"the event at t = {t:g} s ({category} {model} {unit!r} {action})"
        if t < 0:
            raise ValueError(f"{where} is before the start")
        if (category, action) not in KINDS:
            done = ", ".join(f"{c} {a}" for c, a in KINDS)
            raise ValueError(f"{where}: a scenario does {done}")
        try:
            events_of, unit_, action_ = ps.resolve_event(category, model, unit, action)
            events_of.check(unit_, action_)
        except (KeyError, ValueError) as error:
            raise ValueError(f"{where}: {str(error).strip(QUOTES)}") from error
        if unit not in ids.get(COMPONENTS[category], {}):
            raise ValueError(f"{where}: {unit!r} is no {COMPONENTS[category][:-1]} of the simulation")
        try:
            inspect.signature(getattr(events_of, action_)).bind(unit_, **kwargs)
        except TypeError as error:
            raise ValueError(f"{where}: {error}") from error
