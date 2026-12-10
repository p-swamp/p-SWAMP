"""Line outages: the branches of the live grid that carry no current, and when they stopped.

The web counterpart of the desktop's ``LineOutageDetectionApp``, which is the ``line-outage`` module
here (``modules/line-outage/``). Event-driven: the log is sent on connect, and again whenever the
module reports a change; the module's other results only say it is alive.
"""

from datetime import datetime

from fastapi import APIRouter, Query, WebSocket

from pswamp_web.pump import serve_updates
from pswamp_web.wire import LineOutageEvents, LineOutageLog

from ..live import LINE_OUTAGE, LIVE, accept
from ..past import AT, outage_events, outages_at, read_at, read_span

router = APIRouter()


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    if not await accept(ws):
        return
    with LIVE.updates(LINE_OUTAGE) as updates:
        await serve_updates(ws, updates, lambda _event: LIVE.outages)


@router.get("/past", operation_id="line_outage_past")
async def past(at: datetime = AT) -> LineOutageLog:
    """The log as it stood at ``at``, folded from the recorded results of the hour before: what is out
    then, and the events that led there. 404 when the results are not recorded."""
    return await read_at(at, lambda moment: outages_at(moment, LIVE.branch_of))


@router.get("/events", operation_id="line_outage_events")
async def events(
    start: datetime = Query(description="The span's start, with a time zone."),
    end: datetime = Query(description="The span's end, with a time zone."),
) -> LineOutageEvents:
    """Every outage event recorded from ``start`` to ``end``, oldest first: what the time bar marks over
    an alarm's span. 404 when the results are not recorded; 422 for a span longer than a day."""
    return await read_span(start, end, lambda first, last: outage_events(first, last, LIVE.branch_of))
