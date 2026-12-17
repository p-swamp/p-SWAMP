"""The grid monitor's player: which source this browser's monitor reads, and its controls.

What: ``/ws`` holds this browser's run of the grid-monitor pipeline (``feeds.REGISTRY``) while it is
open, and sends a ``PlayerState`` whenever the run's player status changes. The playback POSTs
(``shared.playback_router``: play, pause, step, seek, speed, source) steer that run. On the
simulation the run follows the live grid, which the panels then show, as everyone's; on a history
the panels show this browser's replay of it (``feeds.FEEDS``).

Why a socket of its own: the player is per browser, while the panels' sockets each read whatever
feed their browser reads. Holding the run here keeps it for as long as a monitor page is open, and
its ticks start the replay's feed promptly after a switch.
"""

from typing import Literal

from fastapi import APIRouter, WebSocket
from pydantic import BaseModel, Field
from shared import connected_pipeline, get_logger, playback_router, read_client_id

from pswamp_models.player import PlayerStatus
from pswamp_web.pump import serve_ticks

from ..feeds import REGISTRY, feed_for
from ..live import LIVE

logger = get_logger("grid-monitor.player")

# Fast enough for the cursor to move smoothly on the timeline; a status that has not changed is not sent.
PUSH_HZ = 10


class PlayerState(BaseModel):
    """Pushed on connect and whenever the player's status changes."""

    type: Literal["state"] = "state"
    player: PlayerStatus = Field(description="Which source this browser's monitor reads, and where it is.")
    data_rate: float | None = Field(description="Frames per second of the stream shown; null before its first frame.")
    other_grid: bool = Field(
        default=False,
        description="The replay was recorded under another grid model than the live grid's, the one the map draws: "
        "stations of the same name may be connected differently.",
    )


def other_grid(client_id: str) -> bool:
    """Whether this browser's replay says it is of another grid (``cimReferenceId``) than the live one.
    A frame that says none is tied to the live grid's by the pipeline's enrichment."""
    feed = feed_for(client_id)
    if feed.run is None or feed.window.header is None or LIVE.window.header is None:
        return False
    recorded, live = feed.window.header.cimReferenceId, LIVE.window.header.cimReferenceId
    return None not in (recorded, live) and recorded != live


router = APIRouter()
router.include_router(playback_router(REGISTRY, logger, operation_prefix="player", prefix=""))


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    async with connected_pipeline(ws, REGISTRY) as run:
        if run is None:
            return
        client_id = read_client_id(ws)
        last: dict | None = None

        def build() -> PlayerState | None:
            nonlocal last
            header = feed_for(client_id).window.header  # starts a replay's feed right after a switch
            message = PlayerState(
                player=run.status(), data_rate=header.data_rate if header else None, other_grid=other_grid(client_id)
            )
            seen = message.model_dump(exclude={"player": {"timestamp"}})
            if seen == last:
                return None
            last = seen
            return message

        await serve_ticks(ws, PUSH_HZ, build)
