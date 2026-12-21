"""Which modules are analysing the grid this browser reads (live, or its replay), and what they
report; and the feed they read.

The web counterpart of the desktop's ``gui.app_monitoring.AppStatusMonitoringWidget``. A module's
row is its last result's status (each result says it, about once a second or more often); a module
that stops publishing goes stale, which is the absence of a message, so this is a ticker rather than
a subscription.
"""

import time

from fastapi import APIRouter, WebSocket
from shared import read_client_id

from pswamp_web.pump import serve_ticks
from pswamp_web.wire import AppStatusTable

from ..feeds import feed_for
from ..live import accept

# Twice the modules' reporting rate, so a change shows within about half a second.
PUSH_HZ = 2

router = APIRouter()


def status_message(client_id: str | None = None) -> AppStatusTable:
    feed = feed_for(client_id)
    return AppStatusTable(apps=feed.statuses(), server_time=time.time(), feed=feed.feed_status())


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    if await accept(ws):
        client_id = read_client_id(ws)
        await serve_ticks(ws, PUSH_HZ, lambda: status_message(client_id))
