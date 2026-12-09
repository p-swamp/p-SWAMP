"""Oscillations: the modes of the live grid, from the ``n4sid`` and ``mode-bank`` modules.

Event-driven: the state is sent on connect, and again after every N4SID estimate and every update of
the mode bank (each about once a second), whole -- the bank's modes and the estimates of its horizon.
"""

from datetime import datetime

from fastapi import APIRouter, WebSocket

from pswamp_web.pump import serve_updates
from pswamp_web.wire import OscillationState

from ..live import LIVE, OSCILLATIONS, accept
from ..past import AT, oscillations_at, read_at

router = APIRouter()


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    if not await accept(ws):
        return
    with LIVE.updates(OSCILLATIONS) as updates:
        await serve_updates(ws, updates, lambda _event: LIVE.oscillations)


@router.get("/past", operation_id="oscillations_past")
async def past(at: datetime = AT) -> OscillationState:
    """The mode bank and the estimates of its horizon as they stood at ``at``, folded from the
    recorded results. 404 when the results are not recorded."""
    return await read_at(at, oscillations_at)
