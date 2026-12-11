"""What the alarm assistant tells the model about the grid: a short text, built from the live grid's
state alone.

**Measurements and analysis only.** Everything here is what a control room would have: the alarms,
the modules' statuses, the islands the islanding detection found, the lines the line-outage detection
measures at zero current, the oscillation modes of the mode bank, and whether the feed is streaming.
Never the simulation's own account of what it did (its ``SimEvent``s): no real operator has that list,
and an assistant reading it would look cleverer than it could be.

Every part is said, present or not ("no island"), so the model has nothing to fill in; and the whole is
bounded (``MAX_CHARS``): Ollama cuts the *start* of a prompt longer than its context, which is the
system prompt, so a large grid must never make a long text.
"""

from __future__ import annotations

import time
from collections.abc import Iterable

from pswamp_web.wire import Alarm, Island, OscillationMode

NOMINAL_HZ = 50.0
#: Stations of one island listed by name; past that, a count.
MAX_STATIONS = 8
#: Outage transitions and oscillation modes listed, newest or worst first.
MAX_OUTAGE_EVENTS = 6
MAX_MODES = 4
MAX_SITUATION_ALARMS = 10
MAX_OTHER_ALARMS = 5
#: Characters of one alarm's message.
MAX_MESSAGE = 160
#: The facts' hard limit, in characters (about 1500 tokens; the model's context is 4096).
MAX_CHARS = 6000


def facts(live, situation: list[Alarm], now: float | None = None) -> str:
    """The facts on the grid at ``now`` (wall clock, epoch s) for the alarms of one ``situation``."""
    now = time.time() if now is None else now
    ago = lambda t: _ago(now, t)  # noqa: E731
    situation_ids = {alarm.uuid for alarm in situation}
    others = [a for a in live.alarm_list() if a.uuid not in situation_ids and a.t_end is None]
    sections = [
        f"Nominal frequency: {NOMINAL_HZ:g} Hz. Times are relative to now.",
        _section(
            "Alarms in this situation",
            [f"{ago(a.t_start)}: {a.app_name}: {_message(a)}" for a in situation[:MAX_SITUATION_ALARMS]]
            + _more(len(situation), MAX_SITUATION_ALARMS, "alarms"),
        ),
        _section(
            "Other open alarms",
            [f"{ago(a.t_start)}: {a.app_name}: {_message(a)}" for a in others[:MAX_OTHER_ALARMS]]
            + _more(len(others), MAX_OTHER_ALARMS, "alarms"),
        ),
        _section("Status of each analysis module", [f"{s.app_name}: {s.status}" for s in live.statuses()]),
        _islanding(live.islanding, ago),
        _outages(live.outages, ago),
        _oscillations(live.oscillations),
        _feed(live.feed_status()),
    ]
    text = "\n\n".join(sections)
    if len(text) > MAX_CHARS:
        text = text[: MAX_CHARS - 20].rstrip() + "\n[... cut short]"
    return text


def _section(title: str, lines: Iterable[str], empty: str = "None.") -> str:
    lines = list(lines)
    return f"{title.upper()}\n" + "\n".join(f"- {line}" for line in (lines or [empty]))


def _more(total: int, shown: int, what: str) -> list[str]:
    return [f"... and {total - shown} more {what}"] if total > shown else []


def _ago(now: float, t: float | None) -> str:
    if t is None:
        return "at an unknown time"
    seconds = max(0, round(now - t))
    if seconds < 120:
        return f"{seconds} s ago"
    return f"{seconds // 60} min ago"


def _message(alarm: Alarm) -> str:
    """The alarm as the module said it, and whether it has cleared."""
    init = next((e.message for e in alarm.events if e.type == "init"), "")
    cleared = " (cleared since)" if alarm.t_end is not None else ""
    return (init or "alarm raised")[:MAX_MESSAGE] + cleared


def _hz(f: float | None) -> str:
    if f is None:
        return "frequency unknown"
    return f"mean frequency {f:.3f} Hz ({(f - NOMINAL_HZ) * 1000:+.0f} mHz from nominal)"


def _stations(stations: list[str]) -> str:
    if len(stations) <= MAX_STATIONS:
        return f"{len(stations)} station{'s' if len(stations) != 1 else ''} ({', '.join(stations)})"
    return f"{len(stations)} stations ({', '.join(stations[:MAX_STATIONS])}, and {len(stations) - MAX_STATIONS} more)"


def _islanding(result, ago) -> str:
    title = "Islanding detection"
    if result is None:
        return _section(title, [], "No assessment yet.")
    islands: list[Island] = sorted(result.islands, key=lambda i: i.index)
    main = next((i for i in islands if i.index == 0), None)
    split = [i for i in islands if i.index != 0]
    lines = [f"Latest assessment {ago(result.t)}, status {result.status}."]
    if not split:
        lines.append("No island: the grid is one synchronous system.")
    if main is not None:
        # The main system is counted, never listed in full: on a real-size grid it is most stations.
        lines.append(f"Main system: {len(main.stations)} stations, {_hz(main.mean_freq)}.")
    for island in split:
        lines.append(f"Island {island.index}, separated from the main system: {_stations(island.stations)}, {_hz(island.mean_freq)}.")
    return _section(title, lines)


def _outages(log, ago) -> str:
    lines = [f"Measured at zero current now: {', '.join(log.disconnected)}." if log.disconnected else "No line measured at zero current."]
    for event in log.events[:MAX_OUTAGE_EVENTS]:
        what = "current dropped to zero (disconnected)" if event.kind == "disconnect" else "current came back (reconnected)"
        lines.append(f"{ago(event.t)}: {', '.join(event.branches) or ', '.join(event.measurements)}: {what}.")
    lines += _more(len(log.events), MAX_OUTAGE_EVENTS, "earlier changes")
    return _section("Line outage detection (branches named by the grid model)", lines)


def _oscillations(state) -> str:
    title = "Oscillation modes (mode bank)"
    flagged = [m for m in state.modes if m.active and m.level != "OK"]
    flagged.sort(key=lambda m: (m.level != "Emergency", m.damping if m.damping is not None else 1.0))
    if not flagged:
        tracked = sum(1 for m in state.modes if m.active)
        return _section(title, [f"No poorly damped oscillation ({tracked} mode{'s' if tracked != 1 else ''} tracked, all well damped)."])
    limits = f"alert below {state.damping_alert:.0%}, emergency below {state.damping_emergency:.0%} damping"
    lines = [_mode(m, state.stations) for m in flagged[:MAX_MODES]] + _more(len(flagged), MAX_MODES, "modes")
    return _section(f"{title}; {limits}", lines)


def _mode(mode: OscillationMode, stations: list[str]) -> str:
    damping = f"{mode.damping:.1%}" if mode.damping is not None else "unknown"
    largest = sorted(
        ((m, s) for m, s in zip(mode.shape_magnitude, stations) if m is not None), key=lambda pair: pair[0], reverse=True
    )[:3]
    where = f", swinging most at {', '.join(s for _, s in largest)}" if largest else ""
    tentative = " (tentative)" if mode.tentative else ""
    return f"Mode {mode.id}: {mode.frequency_hz:.2f} Hz, damping {damping}, level {mode.level}{tentative}{where}."


def _feed(feed) -> str:
    if not feed.streaming:
        state = f"NOT streaming{f': {feed.error}' if feed.error else ''}."
    else:
        state = f"Streaming, {feed.data_rate:g} frames/s, {feed.n_channels} channels."
    return _section("Measurement feed", [state])
