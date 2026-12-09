"""Islanding detection and its alarms, over the grid this browser reads: live, or its replay.

The web counterpart of the desktop's islanding alarm view and alarm overview. The detector is the
``islanding-detection`` module; its assessments and alarms reach every view of a feed at once
(``VIEWS``), about once a second, and are sent when they arrive.

**An alarm is everyone's who reads its feed.** The live grid is one, so its alarm list is too: an
operator who acknowledges, silences or annotates a live alarm does so for every viewer on live, and
every open view is sent the change at once. Such an action is published on the live run as an
``AlarmAction`` (``LIVE.act``), and applied when it is heard back, so the pipeline's recorder keeps it
beside the alarm. A replay's alarms are its browser's alone, and an action on one is applied to its
feed directly (``nudge``), unrecorded. The commands still say whose browser they come from
(``client_id``), as every command does: it is in the access log, it picks the feed, it is on a recorded
action, and it is not authentication.

Live alarms older than the list's are read from that recorder: ``GET /alarms/history``. The live
assessment at a past time is folded from the recorded results: ``GET /past``.
"""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Query, WebSocket
from pydantic import BaseModel, Field
from shared import ClientId, CommandAck, get_logger, read_client_id

from pswamp_web.pump import serve_updates
from pswamp_web.wire import AlarmList, IslandingPast, IslandingState

from ..feeds import feed_for
from ..live import ALARMS, ISLANDING, LIVE, VIEWS, GridFeed, accept
from ..past import AT, islanding_at, read_at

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


async def _annotate(client_id: str, alarm_uuid: str, event_type, message: str) -> None:
    """Apply one operator action on the alarm, for everyone reading the browser's feed; 404 for an
    alarm not in its list. On the live grid the action is published, and every view hears of it when it
    comes back (503 when the transport will not take it); on a replay it is applied at once."""
    feed = feed_for(client_id)
    if feed is LIVE:
        try:
            done = await LIVE.act(alarm_uuid, event_type, message, client_id)
        except Exception as error:
            logger.exception("could not publish %s on alarm %s", event_type, alarm_uuid)
            raise HTTPException(status_code=503, detail=f"the action could not be published: {error}") from error
    else:
        done = feed.alarms.annotate(alarm_uuid, event_type, message, feed.now())
        if done:
            feed.nudge()
    if not done:
        raise HTTPException(status_code=404, detail=f"no alarm {alarm_uuid}")
    logger.info("alarm %s: %s, from client %s", alarm_uuid, event_type, client_id)


@router.post("/alarms/{alarm_uuid}/acknowledge", operation_id="islanding_acknowledge")
async def acknowledge(alarm_uuid: str, client_id: ClientId) -> CommandAck:
    """Mark an alarm as seen by an operator."""
    await _annotate(client_id, alarm_uuid, "acknowledge", "Acknowledged by operator")
    return CommandAck(applied="acknowledge")


@router.post("/alarms/{alarm_uuid}/silence", operation_id="islanding_silence")
async def silence(alarm_uuid: str, client_id: ClientId) -> CommandAck:
    """Stop an alarm from asserting itself, without resolving it."""
    await _annotate(client_id, alarm_uuid, "silence", "Silenced by operator")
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
    await _annotate(client_id, alarm_uuid, "user_message", note)
    return CommandAck(applied="annotate")


# --- the recorded alarms ----------------------------------------------------

#: The most alarms one history read returns: a longer span is asked for in parts.
MAX_HISTORY = 2000


@router.get("/alarms/history", operation_id="islanding_alarm_history")
async def alarm_history(
    start: datetime | None = Query(None, description="From this instant (default: a week before `end`)."),
    end: datetime | None = Query(None, description="Until this instant, exclusive (default: now)."),
) -> AlarmList:
    """The alarms the pipeline recorded an event of between ``start`` and ``end``, newest first, as
    the alarm list shows them: each with its operators' actions and its module's dashboard. The list
    the socket sends holds the last day's; this reads further back. 404 when nothing is recorded."""
    end = end or datetime.now(UTC)
    start = start or end - timedelta(days=7)
    if start.tzinfo is None or end.tzinfo is None:
        raise HTTPException(status_code=422, detail="start and end need a time zone")
    if start >= end:
        raise HTTPException(status_code=422, detail="start must be before end")
    alarms = await LIVE.alarm_history(start, end, MAX_HISTORY)
    if alarms is None:
        raise HTTPException(status_code=404, detail="this pipeline records no alarms")
    return AlarmList(alarms=alarms)


# --- a past time ------------------------------------------------------------


@router.get("/past", operation_id="islanding_past")
async def past(at: datetime = AT) -> IslandingPast:
    """The islanding assessment in force at ``at``, from the recorded results: what the panels showed
    then. The alarm list is not in it: it stays live. 404 when the results are not recorded."""
    return IslandingPast(islanding=await read_at(at, islanding_at))
