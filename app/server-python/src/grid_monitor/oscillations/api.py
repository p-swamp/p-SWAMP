"""Oscillations: the modes of the live grid, from the ``n4sid`` and ``mode-bank`` modules.

Event-driven: the state is sent on connect, and again after every N4SID estimate and every update of
the mode bank (each about once a second), whole -- the bank's modes and the estimates of its horizon.
"""

from fastapi import APIRouter, WebSocket

from pswamp_web.pump import serve_updates

from ..live import LIVE, OSCILLATIONS, accept

router = APIRouter()


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    if not await accept(ws):
        return
    with LIVE.updates(OSCILLATIONS) as updates:
        await serve_updates(ws, updates, lambda _event: LIVE.oscillations)
