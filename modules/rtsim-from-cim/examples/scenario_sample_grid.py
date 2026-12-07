"""A scenario for the sample grid: the Alpha-Beta line out and back, a fault cleared, a load step.

Run it with ``RTSIM_EVENTS`` naming this file (``RTSIM`` being the source's name). Times are seconds from
the start of the simulation, or from its last reset; units are named as the model names them, after the
CIM objects. The table is TOPS's (``tops.simulator.EventSchedule``); ``kwargs`` may be left out.

``LOOP``: 60 s after the start the simulation is reset, and the scenario runs again; leave it out to run
the scenario once.
"""

EVENTS = [
    ["t", "category", "model", "unit", "action", "kwargs"],
    [10.0, "lines", "Line", "Alpha-Beta 400 kV line", "disconnect", None],
    [20.0, "lines", "Line", "Alpha-Beta 400 kV line", "connect", None],
    [30.0, "buses", "", "Beta CN B1", "short_circuit", {"y": 1e6}],
    [30.1, "buses", "", "Beta CN B1", "clear_short_circuit", None],
    [40.0, "loads", "Load", "Gamma load LC", "set_power", {"P": 900.0}],
]

LOOP = 60.0
