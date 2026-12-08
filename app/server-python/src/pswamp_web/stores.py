# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""The alarm list's state machine, fed the alarm events modules publish.

The desktop package has its equivalent in ``coordination.AlarmMonitor``, but there
the useful logic sits inside a ``for message in consumer:`` loop over a Kafka
topic, so it cannot be reused without a broker. What is reimplemented here is only
the state machine part; the shapes match, so folding it back as the pure half of
that class is mechanical.
"""

import time
from collections import OrderedDict

from pswamp_models.common import AlarmAction
from pswamp_models.common import AlarmEvent as AlarmMessage

from .wire import Alarm, AlarmEntry

# How long an application may go unheard before its row is shown as stale. Same
# three seconds the Qt status table greys out after.
STALE_AFTER = 3.0


class AlarmStore:
    """Alarm lifecycle, driven by the events applications publish.

    The transitions are p-SWAMP's, from ``AlarmMonitor.run_alarm_consumer``:
    an "init" event opens an alarm as unseen, "not_critical" closes it out,
    and acknowledging or silencing it are operator actions from the UI. An
    alarm is closed once: a later "not_critical" for it changes nothing.

    It is fed a module's ``AlarmEvent`` (``event``) and an operator's
    ``AlarmAction`` (``act``), live or read back from a recorder; a replay's
    list, which nothing records, takes an operator's action directly
    (``annotate``). An event it already holds (same type, time and text) is
    not applied twice, so a list restored from a recording can go on with the
    live run that overlaps it.
    """

    _TRANSITIONS = {
        "init": "unseen",
        "not_critical": "not_critical",
        "acknowledge": "acknowledged",
        "silence": "silenced",
    }

    def __init__(self, limit: int = 200) -> None:
        self._alarms: OrderedDict[str, dict] = OrderedDict()
        self._limit = limit

    def __contains__(self, alarm_id: str) -> bool:
        return str(alarm_id) in self._alarms

    def handle(self, message: dict) -> None:
        """Apply one alarm event.

        Note the coercions. Upstream puts a ``uuid.UUID`` and a ``datetime``
        straight into this message, neither of which JSON can carry -- which is
        precisely why the streaming layer falls back to pickling. Normalising
        here keeps that problem contained rather than changing a message shape
        that existing consumers depend on.
        """
        alarm_id = str(message["uuid"])
        event_type = message.get("type", "user_message")
        time_stamp = message["time_stamp"]
        t = (
            time_stamp.timestamp()
            if hasattr(time_stamp, "timestamp")
            else float(time_stamp)
        )

        alarm = self._alarms.get(alarm_id)
        if alarm is not None and event_type == "not_critical" and alarm["t_end"] is not None:
            # Closed already, by ``retire``: a module reset by a replay's seek clears its alarm too,
            # at the instant sought to, which may be before the alarm began.
            return
        if alarm is None:
            alarm = {
                "uuid": alarm_id,
                "app_uuid": str(message.get("app", "")),
                "app_name": message.get("app_name", "unknown"),
                "t_start": t,
                "t_end": None,
                "status": "unseen",
                "events": [],
                "subject": None,
            }
            self._alarms[alarm_id] = alarm
            while len(self._alarms) > self._limit:
                self._alarms.popitem(last=False)

        text = str(message.get("message", ""))
        if any(e.t == t and e.type == event_type and e.message == text for e in alarm["events"]):
            return
        alarm["events"].append(AlarmEntry(t=t, type=event_type, message=text))
        if event_type == "init" and message.get("subject") is not None:
            # What the alarm is about is the module's to say, when it issues it; no later event
            # (an operator's, or the clearing of a restarted module's) carries one, nor erases it.
            alarm["subject"] = dict(message["subject"])
        status = self._TRANSITIONS.get(event_type)
        if status is not None:
            alarm["status"] = status
        if event_type == "not_critical":
            alarm["t_end"] = t

    def retire(self, app_uuid: str, t: float, message: str) -> bool:
        """Close out every alarm ``app_uuid`` left open: that instance is gone, and will never
        send their ``not_critical``. Returns whether there was any."""
        open_ = [a for a in self._alarms.values() if a["app_uuid"] == app_uuid and a["t_end"] is None]
        for alarm in open_:
            self.handle(
                {
                    "uuid": alarm["uuid"],
                    "time_stamp": t,
                    "app": app_uuid,
                    "app_name": alarm["app_name"],
                    "type": "not_critical",
                    "message": message,
                }
            )
        return bool(open_)

    def annotate(self, alarm_id: str, event_type: str, message: str, t: float | None = None) -> bool:
        """Record an operator action at ``t`` (now, if left out), or at the alarm's last event if that
        is later: its log never runs backwards. Returns False for an unknown alarm."""
        if alarm_id not in self._alarms:
            return False
        self.handle(
            {
                "uuid": alarm_id,
                "time_stamp": max(time.time() if t is None else t, self._alarms[alarm_id]["events"][-1].t),
                "app": self._alarms[alarm_id]["app_uuid"],
                "app_name": self._alarms[alarm_id]["app_name"],
                "type": event_type,
                "message": message,
            }
        )
        return True

    def event(self, message: AlarmMessage) -> None:
        """Apply a module's alarm event."""
        self.handle(
            {
                "uuid": message.alarm_uuid,
                "type": message.type,
                "time_stamp": message.timestamp,
                "app": message.app.uuid,
                "app_name": message.app.name,
                "message": message.message,
                "subject": message.subject,
            }
        )

    def act(self, action: AlarmAction) -> bool:
        """Apply an operator's action, at the time it was taken. False for an alarm not in the
        list (gone past the limit since the action was published)."""
        alarm = self._alarms.get(action.alarm_uuid)
        if alarm is None:
            return False
        self.handle(
            {
                "uuid": action.alarm_uuid,
                "time_stamp": action.timestamp,
                "app": alarm["app_uuid"],
                "app_name": alarm["app_name"],
                "type": action.type,
                "message": action.message,
            }
        )
        return True

    def open_alarms(self) -> list[tuple[str, str]]:
        """``(app_name, app_uuid)`` of each alarm not yet cleared."""
        return [(a["app_name"], a["app_uuid"]) for a in self._alarms.values() if a["t_end"] is None]

    def list(self) -> list[Alarm]:
        """Newest first, the order the Qt alarm overview shows them in."""
        return [Alarm(**alarm) for alarm in reversed(self._alarms.values())]
