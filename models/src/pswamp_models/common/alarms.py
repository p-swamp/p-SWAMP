# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""``AlarmEvent``: a module's alarm was issued, or is no longer critical; ``AlarmAction``: what an
operator did with it.

The desktop package's alarm message as a model. Every module that raises
alarms publishes this one class, so an alarm list reads one topic, as the
desktop's alarms topic is one for every application. ``AppStatus`` is the
status a module derives from its last assessment, which decides when it does.

An alarm's life here is its two module-side events, ``init`` and
``not_critical``, under one ``alarm_uuid``. What a person does with it
(acknowledge, silence, annotate) belongs to whatever keeps the alarm list,
not to the module: that keeper publishes it as an ``AlarmAction`` on the same
run, and applies it when it hears it back. So an alarm's whole history is
messages, which a recorder keeps beside the alarms (ADR-019).

An alarm's ``subject`` says, as data, what in the grid it is about (a mode
bank's mode, say: ``{"mode_id": 3}``), so a view can open on it without
reading the message. Its keys are the module's own (ADR-020).
"""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar, Literal

from .data_model import DataModel
from .examples import Field
from .results import AppIdentity

__all__ = ["AlarmAction", "AlarmActionType", "AlarmEvent", "AppStatus"]

#: A module's status after its last assessment, as the desktop applications set it.
AppStatus = Literal["OK", "Alert", "Emergency"]

#: What an operator can do with an alarm: the desktop's event types for it.
AlarmActionType = Literal["acknowledge", "silence", "user_message"]


class AlarmEvent(DataModel):
    """One step in an alarm's life, as the module that raised it sees it."""

    __example__ = {"app": {"name": "mode-bank"}}

    #: An alarm outlives the process that raised it: a recorder keeps it (ADR-019).
    recordable: ClassVar[bool] = True

    version: Literal["v1"] = "v1"
    timestamp: datetime = Field(description="The assessment the event comes from, in message time.")
    alarm_uuid: str = Field(
        description="The alarm this event belongs to: every event of one alarm shares it.",
        example="0a6f3b2e9c1d4e7f8a5b6c7d8e9f0a1b",
    )
    app: AppIdentity = Field(description="The module instance that raised the alarm.")
    type: Literal["init", "not_critical"] = Field(
        description="'init' when the alarm is issued; 'not_critical' when its condition has cleared.",
        example="init",
    )
    status: AppStatus = Field(description="The module's status when the event was raised.", example="Alert")
    message: str = Field(description="One line for a person.", example="Mode 3 at 0.62 Hz damped 4.1 %")
    subject: dict[str, str | int | float] | None = Field(
        default=None,
        description=(
            "What the alarm is about, as data, in keys the module names (the mode bank: {'mode_id': 3}). "
            "Set on 'init'; null when the module names nothing."
        ),
        example={"mode_id": 3},
    )


class AlarmAction(DataModel):
    """What an operator did with an alarm, published by whatever keeps the alarm list.

    The desktop's operator events on its alarms topic, as their own class: an alarm event is a
    module's, an action a person's. ``type`` is the desktop's event type, so a note is a
    ``user_message``, as there.
    """

    #: Kept with the alarms it acts on (ADR-019).
    recordable: ClassVar[bool] = True

    version: Literal["v1"] = "v1"
    timestamp: datetime = Field(description="When the operator did it, by the clock of the server that took it.")
    alarm_uuid: str = Field(description="The alarm acted on: the ``alarm_uuid`` of its ``AlarmEvent``s.")
    type: AlarmActionType = Field(
        description="'acknowledge' (seen), 'silence' (stop asserting it, without resolving it), or 'user_message' (a note)."
    )
    message: str = Field(description="One line for a person: the note itself, for a 'user_message'.")
    client_id: str = Field(description="The browser the action came from. Not authentication: there is none.")
