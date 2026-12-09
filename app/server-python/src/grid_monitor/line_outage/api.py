"""Line outages: the branches of the live grid that carry no current, and when they stopped.

The web counterpart of the desktop's ``LineOutageDetectionApp``, which is the ``line-outage`` module
here (``modules/line-outage/``). Event-driven: the log is sent on connect, and again whenever the
module reports a change; the module's other results only say it is alive.
"""

from datetime import datetime

from fastapi import APIRouter, WebSocket

from pswamp_web.pump import serve_updates
from pswamp_web.wire import LineOutageLog

from ..live import LINE_OUTAGE, LIVE, accept
from ..past import AT, outages_at, read_at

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
