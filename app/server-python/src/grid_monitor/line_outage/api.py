"""Line outages: the branches of the grid this browser reads (live, or its replay) that carry no
current, and when they stopped.

The web counterpart of the desktop's ``LineOutageDetectionApp``, which is the ``line-outage`` module
here (``modules/line-outage/``). Event-driven: the log is sent on connect, and again whenever the
module reports a change; the module's other results only say it is alive.
"""

from fastapi import APIRouter, WebSocket
from shared import read_client_id

from pswamp_web.pump import serve_updates

from ..feeds import feed_for
from ..live import LINE_OUTAGE, VIEWS, accept

router = APIRouter()


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    if not await accept(ws):
        return
    client_id = read_client_id(ws)
    with VIEWS.updates(client_id, LINE_OUTAGE) as updates:
        await serve_updates(ws, updates, lambda _event: feed_for(client_id).outages)
