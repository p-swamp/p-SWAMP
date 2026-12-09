"""Oscillations: the modes of the grid this browser reads (live, or its replay), from the ``n4sid``
and ``mode-bank`` modules.

Event-driven: the state is sent on connect, and again after every N4SID estimate and every update of
the mode bank (each about once a second), whole -- the bank's modes and the estimates of its horizon.
"""

from datetime import datetime

from fastapi import APIRouter, WebSocket
from shared import read_client_id

from pswamp_web.pump import serve_updates
from pswamp_web.wire import OscillationState

from ..feeds import feed_for
from ..live import OSCILLATIONS, VIEWS, accept
from ..past import AT, oscillations_at, read_at

router = APIRouter()


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    if not await accept(ws):
        return
    client_id = read_client_id(ws)
    with VIEWS.updates(client_id, OSCILLATIONS) as updates:
        await serve_updates(ws, updates, lambda _event: feed_for(client_id).oscillations)



@router.get("/past", operation_id="oscillations_past")
async def past(at: datetime = AT) -> OscillationState:
    """The mode bank and the estimates of its horizon as they stood at ``at``, folded from the
    recorded results. 404 when the results are not recorded."""
    return await read_at(at, oscillations_at)
