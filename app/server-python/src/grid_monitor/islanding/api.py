"""Islanding detection and its alarms, over the grid this browser reads: live, or its replay.

The web counterpart of the desktop's islanding alarm view and alarm overview. The detector is the
``islanding-detection`` module; its assessments and alarms reach every view of a feed at once
(``VIEWS``), about once a second, and are sent when they arrive.

**An alarm is everyone's who reads its feed.** The live grid is one, so its alarm list is too: an
operator who acknowledges, silences or annotates a live alarm does so for every viewer on live, and
every such view is sent the change at once (``nudge``). A replay's alarms are its browser's alone.
The commands still say whose browser they come from (``client_id``), as every command does: it is in
the access log, it picks the feed, and it is not authentication.
"""

from fastapi import APIRouter, HTTPException, WebSocket
from pydantic import BaseModel, Field
from shared import ClientId, CommandAck, get_logger, read_client_id

from pswamp_web.pump import serve_updates
from pswamp_web.wire import AlarmList, IslandingState

from ..feeds import feed_for
from ..live import ALARMS, ISLANDING, VIEWS, GridFeed, accept

logger = get_logger("grid-monitor.islanding")
router = APIRouter()


def current_message(feed: GridFeed) -> IslandingState:
    return IslandingState(islanding=feed.islanding, alarms=AlarmList(alarms=feed.alarm_list()))


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    if not await accept(ws):
        return
    client_id = read_client_id(ws)
    with VIEWS.updates(client_id, ISLANDING, ALARMS) as updates:
        await serve_updates(ws, updates, lambda _event: current_message(feed_for(client_id)))


# An operator note longer than this is a report, not an annotation; truncated
# rather than rejected so a slip cannot lose what was typed.
MAX_NOTE = 500


class AlarmNote(BaseModel):
    """Body of POST /alarms/{alarm_uuid}/annotate."""

    message: str = Field(
        min_length=1,
        description=(
            "The operator's note. Longer than 500 characters is truncated rather "
            "than rejected, so a slip cannot lose what was typed."
        ),
    )


# --- REST commands ----------------------------------------------------------
#
# The alarm is a resource with an id, so these read as actions on it:
#
#     POST /api/islanding/alarms/<uuid>/acknowledge


def _annotate(client_id: str, alarm_uuid: str, event_type: str, message: str) -> None:
    """Apply one operator event to the alarm, for everyone reading the browser's feed, or 404."""
    feed = feed_for(client_id)
    if not feed.alarms.annotate(alarm_uuid, event_type, message, feed.now()):
        raise HTTPException(status_code=404, detail=f"no alarm {alarm_uuid}")
    logger.info("alarm %s: %s, from client %s", alarm_uuid, event_type, client_id)
    feed.nudge()


@router.post("/alarms/{alarm_uuid}/acknowledge", operation_id="islanding_acknowledge")
async def acknowledge(alarm_uuid: str, client_id: ClientId) -> CommandAck:
    """Mark an alarm as seen by an operator."""
    _annotate(client_id, alarm_uuid, "acknowledge", "Acknowledged by operator")
    return CommandAck(applied="acknowledge")


@router.post("/alarms/{alarm_uuid}/silence", operation_id="islanding_silence")
async def silence(alarm_uuid: str, client_id: ClientId) -> CommandAck:
    """Stop an alarm from asserting itself, without resolving it."""
    _annotate(client_id, alarm_uuid, "silence", "Silenced by operator")
    return CommandAck(applied="silence")


@router.post("/alarms/{alarm_uuid}/annotate", operation_id="islanding_annotate")
async def annotate(alarm_uuid: str, client_id: ClientId, body: AlarmNote) -> CommandAck:
    """Attach a free-text operator note to an alarm.

    The Qt dialogue's "Annotate" button. The desktop records this as a ``user_message`` event on the
    alarm rather than as a state change, so the same event type is used here.
    """
    note = body.message.strip()[:MAX_NOTE]
    if not note:
        raise HTTPException(status_code=422, detail="note is empty")
    _annotate(client_id, alarm_uuid, "user_message", note)
    return CommandAck(applied="annotate")
