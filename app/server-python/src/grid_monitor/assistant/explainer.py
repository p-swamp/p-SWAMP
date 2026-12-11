"""The alarm assistant: each new alarm situation, explained once by a local model, the text streamed
onto its alarms.

**A situation** is the alarms raised within ``group_s`` of the first: one disturbance raises several
(an island, and a mode-bank alarm per mode it excites), and an operator wants one account of it, not
one per alarm. They share one ``AssistantNote`` (``LiveGrid.notes``), which every alarm view already
receives with the alarm list; nothing else is pushed.

**One explanation at a time**, in the order the situations closed: on a CPU a second call would only
slow the first, and the simulation shares that CPU. An alarm raised while one is written opens the
next situation.

The assistant watches the alarm list (``LIVE.updates(ALARMS)``) rather than the run, so the follower
knows nothing of it: it is one more reader of the live grid, which writes its notes and wakes the
alarm views (at most ``push_every`` while a text grows, so a growing text does not push the alarm
list at the model's pace).
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

from shared import get_logger

from pswamp_web.wire import AssistantNote

from ..live import ALARMS, LiveGrid
from .facts import facts
from .ollama import AssistantError

logger = get_logger("assistant")

#: ``chat(system, user)``: the model's answer, piece by piece (``ollama.chat``, bound to its client).
Chat = Callable[[str, str], AsyncIterator[str]]

#: Situations whose notes are kept: every alarm view receives every note with the alarm list, each
#: with its facts, so an older situation's alarms go back to having none.
KEEP_SITUATIONS = 10

SYSTEM_PROMPT = """\
You assist the operator of a power grid control room. Alarms have just been raised. Using ONLY the \
facts below, explain the situation to the operator in 3 to 5 short sentences of plain English:
1. what happened, 2. where (name the stations, lines and islands from the facts),
3. how severe it is, 4. what the operator should check or watch next.
Do not invent causes, equipment, places or numbers that the facts do not give. If the facts do not \
tell what caused it, say so. No headings, no lists, no preamble."""


def prompt(text: str) -> str:
    return f"Facts from the grid monitor:\n\n{text}\n\nExplain the situation."


@dataclass
class _Situation:
    note: AssistantNote
    alarms: list[str] = field(default_factory=list)


class Assistant:
    def __init__(self, live: LiveGrid, chat: Chat, *, model: str, group_s: float = 5.0, push_every: float = 1.0) -> None:
        self.live = live
        self._chat = chat
        self.model = model
        self.group_s = group_s
        self.push_every = push_every
        self._seen: set[str] = set()
        self._gathering: _Situation | None = None
        self._closing: asyncio.TimerHandle | None = None
        self._ready: asyncio.Queue[_Situation] = asyncio.Queue()
        self._kept: list[_Situation] = []

    async def run(self) -> None:
        """Explain every alarm situation until cancelled."""
        with self.live.updates(ALARMS) as woken:
            worker = asyncio.create_task(self._work(), name="assistant.work")
            try:
                self.notice()
                while True:
                    await woken.get()
                    self.notice()
            finally:
                if self._closing is not None:
                    self._closing.cancel()
                worker.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await worker

    def notice(self) -> None:
        """Take every alarm raised since the last look into the situation being gathered, opening one
        if there is none."""
        alarms = self.live.alarms.list()  # newest first
        new = [a for a in reversed(alarms) if a.uuid not in self._seen and any(e.type == "init" for e in a.events)]
        self._seen = {a.uuid for a in alarms}  # an alarm the list dropped never comes back
        if not new:
            return
        if self._gathering is None:
            self._gathering = _Situation(AssistantNote(state="waiting", model=self.model))
            self._closing = asyncio.get_running_loop().call_later(self.group_s, self._close)
        for alarm in new:
            self._gathering.alarms.append(alarm.uuid)
            self.live.notes[alarm.uuid] = self._gathering.note
        self.live.wake(ALARMS)

    def _close(self) -> None:
        situation, self._gathering, self._closing = self._gathering, None, None
        if situation is not None:
            self._ready.put_nowait(situation)

    async def _work(self) -> None:
        while True:
            situation = await self._ready.get()
            self._keep(situation)
            await self.explain(situation)

    def _keep(self, situation: _Situation) -> None:
        self._kept.append(situation)
        while len(self._kept) > KEEP_SITUATIONS:
            for uuid in self._kept.pop(0).alarms:
                self.live.notes.pop(uuid, None)

    async def explain(self, situation: _Situation) -> None:
        """Ask the model about ``situation`` and write its answer onto the note as it comes."""
        note = situation.note
        wanted = set(situation.alarms)
        alarms = sorted((a for a in self.live.alarm_list() if a.uuid in wanted), key=lambda a: a.t_start)
        note.facts = facts(self.live, alarms)
        note.state, note.started_at = "writing", time.time()
        self.live.wake(ALARMS)
        started = last_push = time.monotonic()
        try:
            async for piece in self._chat(SYSTEM_PROMPT, prompt(note.facts)):
                note.text += piece
                if time.monotonic() - last_push >= self.push_every:
                    last_push = time.monotonic()
                    self.live.wake(ALARMS)
            note.text = note.text.strip()
            if note.text:
                note.state = "done"
            else:
                note.state, note.error = "failed", "the model wrote nothing"
        except AssistantError as exc:
            note.state, note.error = "failed", str(exc)
            logger.warning("no explanation for %s: %s", ", ".join(situation.alarms), exc)
        except Exception:  # an explanation that failed must not end the assistant
            logger.exception("no explanation for %s", ", ".join(situation.alarms))
            note.state, note.error = "failed", "the assistant failed (see the server log)"
        finally:
            note.elapsed_s = round(time.monotonic() - started, 1)
            self.live.wake(ALARMS)
        logger.info("explained %s in %.1f s (%s)", ", ".join(situation.alarms), note.elapsed_s, note.state)
