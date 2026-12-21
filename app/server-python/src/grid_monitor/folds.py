"""How a module's results fold into what the grid monitor's panels draw: one pure function per kind of
result, ``(state, result) -> state``.

``live.GridFeed`` folds a run's results with these: the live run's, and a browser's replay's. A view
of the grid at another time (the results kept by a recorder, or computed again by a replay) folds its
results with the same functions, so that it shows what the live run would have shown. Nothing here keeps state, reads the clock or
changes its arguments. What a fold needs besides the state and the result (the window's layout, the
branch a current measures) is passed in.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from pswamp_models.islanding_detection import IslandingDetectionResult
from pswamp_models.line_outage import LineOutageResult, MeasuredCurrent
from pswamp_models.mode_bank import ModeBankResult
from pswamp_models.n4sid import ModeEstimationResult
from pswamp_models.pmu import PmuHeader
from pswamp_web.wire import (
    Island,
    IslandingParameters,
    IslandingResult,
    LineOutageEvent,
    LineOutageLog,
    OscillationEstimates,
    OscillationMode,
    OscillationState,
    sample,
)

#: Events the outage log keeps.
OUTAGE_LOG = 100

#: One N4SID estimate the oscillations panel keeps: (t, frequency, damping, amplitude).
Estimate = tuple[float, float, float, float | None]


# --- islanding --------------------------------------------------------------


def fold_islanding(header: PmuHeader | None, result: IslandingDetectionResult) -> IslandingResult | None:
    """The assessment as the panels want it: every group, the main system first, each with its
    mean frequency over the module's window. The module lists the islands and the stations in no
    group; the main system is the rest of the frequency stations of the layout it assessed, read from
    ``header``. ``None`` when that is not the layout ``header`` describes (the simulation has just
    rebuilt its model): keep the last assessment then."""
    body, parameters = result.result, result.parameters
    main = body.main_stations(header) if header is not None else None
    if main is None:
        return None
    groups = [(main, body.main_mean_freq), *((island.stations, island.mean_freq) for island in body.islands)]
    return IslandingResult(
        t=result.timestamp.timestamp(),
        app_uuid=result.app.uuid,
        app_name=result.app.name,
        status=body.status,
        islands=[
            Island(index=index, stations=stations, mean_freq=sample(mean_freq))
            for index, (stations, mean_freq) in enumerate(groups)
        ],
        parameters=IslandingParameters(
            window_length=float(parameters.get("window_length_s", 10.0)),
            mean_threshold=float(parameters.get("mean_threshold", 0.0)),
            eval_freq=float(parameters.get("eval_freq", 0.0)),
        ),
    )


def island_of(islanding: IslandingResult) -> dict[str, int]:
    """Each station's island (0 is the main system)."""
    return {station: island.index for island in islanding.islands for station in island.stations}


# --- line outage ------------------------------------------------------------


def fold_outages(
    log: LineOutageLog, result: LineOutageResult, branch_of: Callable[[MeasuredCurrent], str]
) -> tuple[LineOutageLog, bool]:
    """The log with one assessment folded in, newest first, and whether anything a view shows
    changed. ``branch_of`` names the branch a current measures."""
    body = result.result
    t = result.timestamp.timestamp()
    disconnected = sorted({branch_of(current) for current in body.disconnected})
    events = [
        LineOutageEvent(
            t=t,
            kind=change.kind,
            stations=[current.station for current in change.currents],
            measurements=[current.channel for current in change.currents],
            branches=sorted({branch_of(current) for current in change.currents}),
        )
        for change in body.changes
    ]
    changed = bool(events) or disconnected != log.disconnected or log.app_uuid != result.app.uuid
    folded = LineOutageLog(
        app_uuid=result.app.uuid,
        app_name=result.app.name,
        window_length=float(result.parameters.get("window_s", 0.0)),
        events=(events[::-1] + log.events)[:OUTAGE_LOG],
        disconnected=disconnected,
    )
    return folded, changed


# --- oscillations -----------------------------------------------------------


@dataclass(frozen=True)
class Oscillations:
    """What the oscillations panel is drawn from: the state it is sent, and the N4SID estimates of
    the bank's horizon as they came (``state.estimates`` holds them rounded for the wire), of the
    layout ``estimates_of``."""

    state: OscillationState = field(default_factory=OscillationState)
    estimates: tuple[Estimate, ...] = ()
    estimates_of: str | None = None


def fold_estimate(oscillations: Oscillations, result: ModeEstimationResult) -> Oscillations:
    """Keep one window's electromechanical modes (the positive frequency of each pair) for the
    bank's horizon. A new layout starts over: its windows are of other columns."""
    body, t, state = result.result, result.timestamp.timestamp(), oscillations.state
    kept = oscillations.estimates if body.header_id == oscillations.estimates_of else ()
    new = tuple(
        (t, mode.frequency_hz, mode.damping, mode.amplitude)
        for mode in body.modes
        if mode.electromechanical and mode.frequency_hz is not None and mode.frequency_hz > 0 and mode.damping is not None
    )
    estimates = tuple(e for e in (*kept, *new) if e[0] >= t - state.horizon)
    update: dict = {
        "estimates": OscillationEstimates(
            t=[round(e[0], 3) for e in estimates],
            frequency_hz=[round(e[1], 4) for e in estimates],
            damping=[round(e[2], 4) for e in estimates],
            amplitude=[sample(e[3], 5) for e in estimates],
        )
    }
    if "window_s" in result.parameters:
        update["window_length"] = float(result.parameters["window_s"])
    return Oscillations(state=state.model_copy(update=update), estimates=estimates, estimates_of=body.header_id)


def fold_bank(oscillations: Oscillations, result: ModeBankResult) -> Oscillations:
    """The bank as the panel draws it: every mode, its shape over the stations of its layout."""
    body, parameters, state = result.result, result.parameters, oscillations.state
    update = {
        "app_uuid": result.app.uuid,
        "app_name": result.app.name,
        "t": result.timestamp.timestamp(),
        "status": body.status,
        "horizon": float(parameters.get("horizon", state.horizon)),
        "damping_alert": float(parameters.get("damping_alert", state.damping_alert)),
        "damping_emergency": float(parameters.get("damping_emergency", state.damping_emergency)),
        "stations": [channel.station for channel in body.channels],
        "modes": [
            OscillationMode(
                id=mode.id,
                frequency_hz=round(mode.frequency_hz, 4),
                damping=sample(mode.damping, 4),
                excitation=sample(mode.excitation, 5),
                level=mode.level,
                active=mode.active,
                tentative=mode.tentative,
                first_seen=mode.first_seen.timestamp(),
                last_seen=mode.last_seen.timestamp(),
                shape_magnitude=[sample(m, 3) for m in mode.shape_magnitude],
                shape_angle_deg=[sample(a, 1) for a in mode.shape_angle_deg],
            )
            for mode in body.modes
        ],
    }
    return Oscillations(
        state=state.model_copy(update=update),
        estimates=oscillations.estimates,
        estimates_of=oscillations.estimates_of,
    )
