# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""``Command``: the base of every typed message going upstream.

**A command's class is its address.** Each class travels on its own topic
(``SeekCommand`` → ``<app>.seek.command``), and exactly one part of a pipeline
declares that it handles it: the player, or one module. Anyone may publish a
command (the web API, a module); anyone may subscribe to its topic to watch. The
fields are the arguments, validated where the command is built.

The commands themselves live with whoever receives them: the player's in
``pswamp_models.player``, a module's in its own producer folder.

``request_id`` is generated when a command is built. Whatever answers the
command carries it: a module's result, or an ``ErrorEvent`` if it was refused.

``timestamp`` is when the command was issued (wall clock), set when it is
built. A receiver does not apply one that reaches it too long after, so a
command is applied soon after it was acknowledged, or reported.
"""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar, Literal
from uuid import uuid4

from .data_model import DataModel, topic_from_name
from .examples import Field
from .utc import UTC

__all__ = ["ACTS_ON", "ActsOn", "Command"]

#: What a command acts on.
ActsOn = Literal["grid", "simulation", "replay", "module"]

#: Each value of ``ActsOn``, in words: what a reader of the topics is told.
ACTS_ON: dict[str, str] = {
    "grid": "an operation on the grid, as an operator performs it on the real grid too (open a breaker, "
    "take a line out of service); here the live simulation carries it out",
    "simulation": "drives the simulation only, to stage a scenario (a line trip, a short circuit, a load step, "
    "a reset): it has no counterpart in operating a real grid",
    "replay": "controls the replay of a recording (play, pause, seek, switch source); the grid is not touched",
    "module": "a setting of an analysis module, or a question to it; the grid is not touched",
}


class _Name:
    """``Command.name``: the class name without ``Command``, dotted:
    ``SwitchSourceCommand`` → ``switch.source``. What logs and acks call it."""

    def __get__(self, instance: object, owner: type[Command]) -> str:
        return topic_from_name(owner.__name__.removesuffix("Command") or owner.__name__)


class Command(DataModel):
    """One upstream action. Subclass it; the subclass is the address."""

    version: Literal["v1"] = "v1"
    request_id: str = Field(
        default_factory=lambda: uuid4().hex,
        description="Generated when the command is built; whatever answers it (a result, an ErrorEvent) carries it.",
        example="5d0c8a3f1e2b4c6d9a7e0f1b2c3d4e5f",
    )
    timestamp: datetime | None = Field(
        default_factory=lambda: datetime.now(UTC),
        description="When it was issued. A receiver does not apply one that reaches it too long after.",
    )
    client_id: str | None = Field(default=None, description="The client that issued it, if any.", example="4812937")

    name: ClassVar[_Name] = _Name()
    #: A setting, not an action: a run sends the last one it saw again to a
    #: module instance that is rebuilt (a worker restart), so the setting
    #: survives. Applying one twice must change nothing.
    sticky: ClassVar[bool] = False
    #: What the command acts on, which says whether it has a real-world counterpart.
    #: Every concrete command says it (``models/tests/test_models_commands.py``);
    #: see ``ACTS_ON``.
    acts_on: ClassVar[ActsOn | None] = None
