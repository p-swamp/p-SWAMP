"""The alarm assistant's settings, from the environment. With ``ASSISTANT_URL`` unset it is off."""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_MODEL = "qwen2.5:3b"


@dataclass(frozen=True)
class AssistantSettings:
    #: Ollama's base url (``http://ollama:11434`` in the compose overlay).
    url: str
    #: The model, as Ollama names it.
    model: str = DEFAULT_MODEL
    #: Seconds an alarm waits for related ones, which join its situation.
    group_s: float = 5.0
    #: Seconds one explanation may take, all told (a 3B model on a CPU writes ~5-15 words/s).
    timeout_s: float = 300.0
    #: CPU threads Ollama may use; ``None``: its own choice. Leave cores to the simulation.
    threads: int | None = None

    @classmethod
    def from_env(cls) -> AssistantSettings | None:
        """``ASSISTANT_URL``, ``ASSISTANT_MODEL``, ``ASSISTANT_GROUP_S``, ``ASSISTANT_TIMEOUT_S`` and
        ``ASSISTANT_THREADS``; ``None`` without a url. A malformed number is an error, so the server
        does not start with a setting it ignored."""
        url = os.environ.get("ASSISTANT_URL", "").strip().rstrip("/")
        if not url:
            return None
        model = os.environ.get("ASSISTANT_MODEL", "").strip() or DEFAULT_MODEL
        # A cpu cap such as 1.5 (docker-compose.assistant.yml passes ASSISTANT_CPUS) is 1 thread.
        threads = _number("ASSISTANT_THREADS", None, float)
        return cls(
            url=url,
            model=model,
            group_s=_number("ASSISTANT_GROUP_S", cls.group_s, float),
            timeout_s=_number("ASSISTANT_TIMEOUT_S", cls.timeout_s, float),
            threads=max(1, int(threads)) if threads else None,
        )


def _number(variable: str, default, kind):
    value = os.environ.get(variable, "").strip()
    if not value:
        return default
    try:
        number = kind(value)
    except ValueError:
        raise ValueError(f"{variable} must be a number, not {value!r}") from None
    if number < 0:
        raise ValueError(f"{variable} must not be negative, not {value!r}")
    return number
