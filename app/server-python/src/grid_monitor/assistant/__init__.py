"""The alarm assistant (a demonstration): when alarms come in, a local language model, served by Ollama,
explains the situation to the operator in a few sentences, and the text is streamed onto the alarms.

Off unless ``ASSISTANT_URL`` names an Ollama (``docker-compose.assistant.yml`` starts one); then the
alarm views get an ``assistant`` note on each alarm (``pswamp_web.wire.AssistantNote``). It reads the
live grid only (``live.LIVE``), never the simulation's own events: see ``facts``. A package with no
route: server.py enters its ``lifespan`` as a service, after the live grid's follower.
``doc/alarm-assistant.md`` is how to run it.
"""

from __future__ import annotations

import asyncio
import contextlib
from functools import partial

import httpx

from ..live import LIVE
from . import ollama
from .explainer import Assistant, logger
from .settings import AssistantSettings

__all__ = ["lifespan"]


@contextlib.asynccontextmanager
async def lifespan(app):
    """Explain the live grid's alarms for as long as the server is up, if an Ollama is configured."""
    settings = AssistantSettings.from_env()
    if settings is None:
        yield
        return
    logger.info("explaining alarms with %s at %s", settings.model, settings.url)
    async with httpx.AsyncClient() as client:
        assistant = Assistant(LIVE, partial(ollama.chat, client, settings), model=settings.model, group_s=settings.group_s)
        tasks = [
            asyncio.create_task(_warm_up(client, settings), name="assistant.warm-up"),
            asyncio.create_task(assistant.run(), name="assistant.run"),
        ]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


#: Seconds between two tries at loading the model: on a first run it is still being downloaded.
WARM_UP_RETRY_S = 30.0


async def _warm_up(client: httpx.AsyncClient, settings: AssistantSettings) -> None:
    """Load the model, trying again until it can be: an alarm meanwhile says why it cannot."""
    while True:
        try:
            await ollama.warm_up(client, settings)
            logger.info("%s is loaded", settings.model)
            return
        except ollama.AssistantError as exc:
            logger.warning("could not load %s yet: %s; trying again in %.0f s", settings.model, exc, WARM_UP_RETRY_S)
        await asyncio.sleep(WARM_UP_RETRY_S)
