"""Ollama's chat api, streamed: the one place the alarm assistant talks to the model.

``POST /api/chat`` with ``stream: true`` answers one JSON object per line, each with the next piece of
the message (``{"message": {"content": "..."}, "done": false}``), the last with ``done: true``. A
failure is said as ``{"error": "..."}``, with a 404 when the model has not been pulled yet.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx

from .settings import AssistantSettings

#: Ollama's options for an explanation: steady wording, a few sentences, a context the facts fit in
#: with room to spare (``facts.MAX_CHARS``).
OPTIONS = {"temperature": 0.2, "num_predict": 300, "num_ctx": 4096}
#: How long Ollama keeps the model loaded after a call: between alarms, it should not load it again.
KEEP_ALIVE = "24h"


class AssistantError(Exception):
    """Why there is no explanation, in a few words an operator can read."""


def _options(settings: AssistantSettings) -> dict:
    return OPTIONS | ({"num_thread": settings.threads} if settings.threads else {})


async def chat(client: httpx.AsyncClient, settings: AssistantSettings, system: str, user: str) -> AsyncIterator[str]:
    """The model's answer to ``user`` under ``system``, piece by piece as it is written."""
    body = {
        "model": settings.model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "stream": True,
        "keep_alive": KEEP_ALIVE,
        "options": _options(settings),
    }
    timeout = httpx.Timeout(settings.timeout_s, connect=5.0)
    try:
        async with client.stream("POST", f"{settings.url}/api/chat", json=body, timeout=timeout) as response:
            if response.status_code >= 400:
                raise AssistantError(_refusal(settings, response.status_code, (await response.aread()).decode(errors="replace")))
            async for line in response.aiter_lines():
                if not line.strip():
                    continue
                piece = json.loads(line)
                if piece.get("error"):
                    raise AssistantError(f"the model failed: {piece['error']}")
                content = (piece.get("message") or {}).get("content", "")
                if content:
                    yield content
                if piece.get("done"):
                    return
    except httpx.ConnectError:
        raise AssistantError(f"cannot reach Ollama at {settings.url}") from None
    except httpx.TimeoutException:
        raise AssistantError(f"no answer from {settings.model} in time") from None
    except httpx.HTTPError as exc:
        raise AssistantError(f"the connection to Ollama failed: {type(exc).__name__}") from None
    except json.JSONDecodeError:
        raise AssistantError("Ollama sent something that is not its chat stream") from None


def _refusal(settings: AssistantSettings, status: int, text: str) -> str:
    try:
        reason = json.loads(text).get("error", text)
    except (json.JSONDecodeError, AttributeError):
        reason = text
    if status == 404:
        return f"the model {settings.model} is not available yet (is it still downloading?)"
    return f"Ollama refused ({status}): {str(reason).strip()[:200]}"


async def warm_up(client: httpx.AsyncClient, settings: AssistantSettings) -> None:
    """Have Ollama load the model now, so the first alarm does not wait for it to come off the disk
    (seconds on a CPU). Raises ``AssistantError`` when it cannot."""
    body = {"model": settings.model, "messages": [], "keep_alive": KEEP_ALIVE, "stream": False, "options": _options(settings)}
    try:
        response = await client.post(f"{settings.url}/api/chat", json=body, timeout=httpx.Timeout(settings.timeout_s, connect=5.0))
    except httpx.ConnectError:
        raise AssistantError(f"cannot reach Ollama at {settings.url}") from None
    except httpx.HTTPError as exc:
        raise AssistantError(f"the connection to Ollama failed: {type(exc).__name__}") from None
    if response.status_code >= 400:
        raise AssistantError(_refusal(settings, response.status_code, response.text))
