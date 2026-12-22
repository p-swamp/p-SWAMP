"""The grid monitor at a past time: what each panel would have shown then, from what the pipeline
recorded (ADR-019).

The modules' results come from the source that holds them (``live.RESULTS``, a recorder), and are folded with the functions the live
follower folds them with (``folds.py``), so a panel at a past time shows what it showed live. A frame
comes from the source that holds the frames (``live.FRAMES``, opt-in): a recorder or a remote history,
read alike. Each read is plain blocking code, run off
the loop (``read_at``), and each is a fetch of one instant, ``at``: the trial of
``doc/WIP-adr-019-plan.md``, step 5.

What is not here stays live at a past time: the alarm list and the modules' statuses, which an
operator acts on now.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from typing import TypeVar

from fastapi import HTTPException, Query

from pswamp_models.common import DataModel
from pswamp_models.islanding_detection import IslandingDetectionResult
from pswamp_models.line_outage import LineOutageResult, MeasuredCurrent
from pswamp_models.mode_bank import ModeBankResult
from pswamp_models.n4sid import ModeEstimationResult
from pswamp_models.pmu import PmuFrame, PmuHeader
from pswamp_web.wire import IslandingResult, LineOutageEvents, LineOutageLog, OscillationState

from .folds import Oscillations, fold_bank, fold_estimate, fold_islanding, fold_outages
from .live import FRAMES, LIVE, RESULTS, history_source
#: How far back the last islanding assessment is looked for: the detector reports about once a second.
ISLANDING_LOOKBACK = timedelta(seconds=30)
#: How much of the outage log is folded: its events of the hour before, and what is out at the time.
OUTAGE_LOOKBACK = timedelta(hours=1)
#: The longest span whose events are read at once.
MAX_SPAN = timedelta(days=1)
#: How far back the last mode bank result is looked for: the bank reports about once a second, but
#: may have been quiet a while.
OSCILLATION_LOOKBACK = timedelta(minutes=10)
#: Where that look starts, and how much older than the bank's horizon the N4SID estimates read go:
#: the fold keeps those of the horizon before the last of them, which is about now.
RECENT = timedelta(seconds=30)
#: How far back the frame at a time is looked for.
FRAME_LOOKBACK = timedelta(seconds=1)
#: ``end`` is exclusive in a recorder's reads: this past ``at`` takes in what is stamped ``at``.
_INCLUSIVE = timedelta(microseconds=1)

T = TypeVar("T")

#: The query parameter every past read takes.
AT = Query(description="The instant, with a time zone: the panel as it was then.")


class NotRecorded(Exception):
    """What a past read needs is not recorded by this pipeline, or not at that time: a 404."""


def _source(part: str):
    source = history_source(part)
    if source is None:
        raise NotRecorded(f"this pipeline keeps no {part} of its past (GRID_MONITOR_PAST_{part.upper()})")
    return source


def _results(start: datetime, end: datetime, *models: type[DataModel]) -> Iterator[DataModel]:
    topics = [model.topic_name() for model in models]
    try:
        return _source(RESULTS).read_messages(start, end + _INCLUSIVE, topics)
    except ValueError as error:  # the recorder keeps none of them
        raise NotRecorded(str(error)) from error


def frame_at(at: datetime) -> PmuFrame | None:
    """The last frame recorded at or before ``at`` (within ``FRAME_LOOKBACK``); ``None`` when there is none."""
    last = None
    for frame in _source(FRAMES).read(at - FRAME_LOOKBACK, at + _INCLUSIVE):
        if last is None or frame.timestamp >= last.timestamp:
            last = frame
    return last


def header_at(at: datetime) -> PmuHeader | None:
    """The layout of the frames at ``at``: the recorded one, else the live one (the same until the
    simulation rebuilds its model)."""
    try:
        frame = frame_at(at)
    except NotRecorded:
        frame = None
    return frame.header if frame is not None else LIVE.window.header


def islanding_at(at: datetime) -> IslandingResult | None:
    """The islanding assessment in force at ``at``; ``None`` when there was none, or it was made on
    a layout other than the frames' then."""
    last = None
    for result in _results(at - ISLANDING_LOOKBACK, at, IslandingDetectionResult):
        last = result
    if last is None:
        return None
    header = header_at(at)
    return fold_islanding(header, last) if header is not None else None


def outages_at(at: datetime, branch_of: Callable[[MeasuredCurrent], str]) -> LineOutageLog:
    """The line-outage log as it stood at ``at``: the events of the ``OUTAGE_LOOKBACK`` before it."""
    log = LineOutageLog(events=[])
    for result in _results(at - OUTAGE_LOOKBACK, at, LineOutageResult):
        log, _ = fold_outages(log, result, branch_of)
    return log


def _last(start: datetime, end: datetime, model: type[T]) -> T | None:
    last = None
    for result in _results(start, end, model):
        last = result
    return last


def outage_events(start: datetime, end: datetime, branch_of: Callable[[MeasuredCurrent], str]) -> LineOutageEvents:
    """Every outage event from ``start`` to ``end``, oldest first: each result folded on its own, so
    none is cut off by the length of the live log."""
    events = []
    for result in _results(start, end, LineOutageResult):
        log, _ = fold_outages(LineOutageLog(events=[]), result, branch_of)
        events.extend(reversed(log.events))
    return LineOutageEvents(events=events)


def oscillations_at(at: datetime) -> OscillationState:
    """The mode bank and the N4SID estimates of its horizon, as they stood at ``at``.

    Only what the folds keep is read: the bank's last result (each replaces the one before, and a
    mode bank result is the large one) and the estimates of its horizon. The bank is folded first,
    since its horizon is what the estimates are kept for."""
    oscillations = Oscillations()
    bank = _last(at - RECENT, at, ModeBankResult)
    if bank is None:
        bank = _last(at - OSCILLATION_LOOKBACK, at - RECENT, ModeBankResult)
    if bank is not None:
        oscillations = fold_bank(oscillations, bank)
    horizon = timedelta(seconds=oscillations.state.horizon)
    for result in _results(at - horizon - RECENT, at, ModeEstimationResult):
        oscillations = fold_estimate(oscillations, result)
    return oscillations.state


async def read_at(at: datetime, read: Callable[[datetime], T]) -> T:
    """``read(at)`` off the loop, as an endpoint answers it: 422 for an instant with no time zone,
    404 with the reason for what is not recorded."""
    if at.tzinfo is None:
        raise HTTPException(status_code=422, detail="at needs a time zone")
    try:
        return await asyncio.to_thread(read, at)
    except NotRecorded as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


async def read_span(start: datetime, end: datetime, read: Callable[[datetime, datetime], T]) -> T:
    """``read(start, end)`` off the loop, as an endpoint answers it: 422 for an instant with no time
    zone or a span that is backwards or longer than ``MAX_SPAN``, 404 for what is not recorded."""
    if start.tzinfo is None or end.tzinfo is None:
        raise HTTPException(status_code=422, detail="start and end need a time zone")
    if end < start or end - start > MAX_SPAN:
        raise HTTPException(status_code=422, detail=f"the span must run forwards, and for at most {MAX_SPAN}")
    try:
        return await asyncio.to_thread(read, start, end)
    except NotRecorded as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
