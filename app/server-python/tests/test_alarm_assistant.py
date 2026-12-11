"""The alarm assistant (grid_monitor.assistant): the facts it gives the model, its situations, its
notes, and Ollama's chat stream. No model runs here: the chat is a stand-in, or Ollama's answers
are replayed through httpx's mock transport."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import httpx
import pytest

from pswamp_models.common import AlarmEvent, AppIdentity
from pswamp_models.mode_bank import BankMode, ModeBankBody, ModeBankResult
from pswamp_models.n4sid import ModeChannel

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
ISLANDING = AppIdentity(name="islanding-detection", uuid="i-1")
BANK = AppIdentity(name="mode-bank", uuid="b-1")


def alarm(uuid: str, app: AppIdentity = ISLANDING, message: str = "Alarm issued.") -> AlarmEvent:
    return AlarmEvent(timestamp=T0, alarm_uuid=uuid, app=app, type="init", status="Emergency", message=message)


def split_grid():
    """A live grid with Gamma split off, the two lines into it out, and a poorly damped mode."""
    from grid_monitor.live import LiveGrid
    from pswamp_web.wire import Island, IslandingParameters, IslandingResult, LineOutageEvent, LineOutageLog

    grid = LiveGrid()
    t = T0.timestamp()
    grid.islanding = IslandingResult(
        t=t, app_uuid="i-1", app_name="islanding-detection", status="Emergency",
        islands=[Island(index=0, stations=["Alpha_400", "Beta_400"], mean_freq=49.98),
                 Island(index=1, stations=["Gamma_400", "Gamma_132"], mean_freq=50.12)],
        parameters=IslandingParameters(window_length=10.0, mean_threshold=0.05, eval_freq=1.0),
    )  # fmt: skip
    lines = ["Alpha-Gamma_400_kV_line", "Beta-Gamma_400_kV_line"]
    grid.outages = LineOutageLog(
        events=[LineOutageEvent(t=t - 10, kind="disconnect", stations=["Gamma_400"], measurements=["I_x"], branches=lines)],
        disconnected=lines,
    )
    mode = BankMode(
        id=3, frequency_hz=0.61, damping=0.021, shape_magnitude=[0.4, 1.0], shape_angle_deg=[0.0, 180.0],
        active=True, tentative=False, first_seen=T0, last_seen=T0, excitation=0.04, level="Emergency",
    )  # fmt: skip
    channels = [ModeChannel(station="Alpha_400", channel="f", used=True), ModeChannel(station="Gamma_400", channel="f", used=True)]
    body = ModeBankBody(header_id="h", channels=channels, modes=[mode], events=[], status="Emergency")
    grid.handle(ModeBankResult(timestamp=T0, app=BANK, parameters={}, result=body))
    return grid


# --- the facts --------------------------------------------------------------


def test_the_facts_say_what_the_modules_found():
    from grid_monitor.assistant.facts import facts

    grid = split_grid()
    grid.handle(alarm("a1"))
    text = facts(grid, grid.alarm_list(), now=T0.timestamp() + 12)
    assert "12 s ago: islanding-detection: Alarm issued." in text
    assert "Main system: 2 stations, mean frequency 49.980 Hz (-20 mHz from nominal)" in text
    assert "Island 1, separated from the main system: 2 stations (Gamma_400, Gamma_132), mean frequency 50.120 Hz (+120 mHz" in text
    assert "Measured at zero current now: Alpha-Gamma_400_kV_line, Beta-Gamma_400_kV_line." in text
    assert "22 s ago: Alpha-Gamma_400_kV_line, Beta-Gamma_400_kV_line: current dropped to zero" in text
    assert "Mode 3: 0.61 Hz, damping 2.1%, level Emergency, swinging most at Gamma_400, Alpha_400." in text
    assert "mode-bank: Emergency" in text  # the severity, which the alarm list does not keep
    assert "NOT streaming" in text


def test_the_facts_say_what_is_absent():
    from grid_monitor.assistant.facts import facts
    from grid_monitor.live import LiveGrid

    text = facts(LiveGrid(), [])
    assert "No assessment yet." in text and "No line measured at zero current." in text
    assert "No poorly damped oscillation (0 modes tracked" in text
    assert "OTHER OPEN ALARMS\n- None." in text


def test_the_facts_stay_short_on_a_large_grid():
    from grid_monitor.assistant.facts import MAX_CHARS, facts
    from pswamp_web.wire import Island, IslandingParameters, IslandingResult, LineOutageEvent, LineOutageLog

    grid = split_grid()
    grid.islanding = IslandingResult(
        t=0.0, app_uuid="i", app_name="islanding-detection", status="Emergency",
        islands=[Island(index=k, stations=[f"Station_number_{k}_{n}" for n in range(300)], mean_freq=50.0) for k in range(40)],
        parameters=IslandingParameters(window_length=10.0, mean_threshold=0.05, eval_freq=1.0),
    )  # fmt: skip
    grid.outages = LineOutageLog(
        events=[LineOutageEvent(t=0.0, kind="disconnect", stations=[], measurements=[], branches=[f"Line_{n}"] * 20) for n in range(200)],
        disconnected=[f"Line_{n}" for n in range(200)],
    )
    for n in range(50):
        grid.handle(alarm(f"a{n}", message="x" * 200))
    text = facts(grid, grid.alarm_list()[:30])
    assert len(text) <= MAX_CHARS and "and 292 more" in text


# --- situations and notes ---------------------------------------------------


class FakeChat:
    def __init__(self, pieces=("The island ", "is Gamma."), error: Exception | None = None, gate: asyncio.Event | None = None):
        self.pieces, self.error, self.gate = pieces, error, gate
        self.calls: list[str] = []

    async def __call__(self, system: str, user: str):
        self.calls.append(user)
        if self.gate is not None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error
        for piece in self.pieces:
            yield piece


def state(grid, uuid: str) -> str | None:
    note = grid.notes.get(uuid)
    return note.state if note is not None else None


async def until(condition, timeout: float = 2.0) -> None:
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.01)


async def running(grid, chat, group_s: float = 0.1):
    from grid_monitor.assistant.explainer import Assistant

    assistant = Assistant(grid, chat, model="test-model", group_s=group_s, push_every=0.0)
    return asyncio.create_task(assistant.run())


async def stop(task: asyncio.Task) -> None:
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_alarms_raised_together_share_one_explanation():
    grid = split_grid()
    chat = FakeChat()
    task = await running(grid, chat)
    try:
        await asyncio.sleep(0)
        grid.handle(alarm("a1"))
        grid.handle(alarm("a2", BANK, "Mode 3 at 0.61 Hz: excited, Emergency."))
        await until(lambda: grid.notes.get("a1") is not None)
        assert grid.notes["a1"].state == "waiting"  # gathering related alarms
        await until(lambda: state(grid, "a1") == "done")
        assert len(chat.calls) == 1 and "Mode 3 at 0.61 Hz" in chat.calls[0] and "Alarm issued." in chat.calls[0]
        listed = {a.uuid: a.assistant for a in grid.alarm_list()}
        assert listed["a1"] == listed["a2"] and listed["a1"].text == "The island is Gamma."
        assert listed["a1"].model == "test-model" and "Island 1" in listed["a1"].facts and listed["a1"].elapsed_s is not None

        grid.handle(alarm("a3"))  # after the situation closed: one of its own
        await until(lambda: "a3" in grid.notes and grid.notes["a3"].state == "done")
        assert len(chat.calls) == 2 and grid.notes["a3"] is not grid.notes["a1"]
    finally:
        await stop(task)


async def test_an_alarm_raised_while_one_is_written_waits_for_the_next_situation():
    grid = split_grid()
    gate = asyncio.Event()
    chat = FakeChat(gate=gate)
    task = await running(grid, chat, group_s=0.05)
    try:
        await asyncio.sleep(0)
        grid.handle(alarm("a1"))
        await until(lambda: state(grid, "a1") == "writing")
        grid.handle(alarm("a2"))
        await asyncio.sleep(0.2)  # its situation closed, and waits
        assert grid.notes["a2"].state == "waiting" and len(chat.calls) == 1
        gate.set()
        await until(lambda: state(grid, "a2") == "done")
        assert len(chat.calls) == 2
    finally:
        await stop(task)


async def test_a_failed_explanation_says_why_and_the_assistant_goes_on():
    from grid_monitor.assistant.ollama import AssistantError

    grid = split_grid()
    task = await running(grid, FakeChat(error=AssistantError("cannot reach Ollama at http://x")))
    try:
        await asyncio.sleep(0)
        grid.handle(alarm("a1"))
        await until(lambda: state(grid, "a1") == "failed")
        assert grid.notes["a1"].error == "cannot reach Ollama at http://x" and not task.done()
    finally:
        await stop(task)


async def test_the_alarm_views_are_woken_as_the_text_grows():
    from grid_monitor.live import ALARMS

    grid = split_grid()
    task = await running(grid, FakeChat(pieces=["a", "b", "c"]))
    try:
        await asyncio.sleep(0)
        with grid.updates(ALARMS, maxsize=100) as woken:
            grid.handle(alarm("a1"))
            await until(lambda: state(grid, "a1") == "done")
            # the alarm, its note opened, writing, each piece (push_every is 0 here), and done
            assert woken.qsize() >= 6
    finally:
        await stop(task)


# --- Ollama -----------------------------------------------------------------


def ollama_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_ollama_s_chat_stream_is_read_piece_by_piece():
    from grid_monitor.assistant import ollama
    from grid_monitor.assistant.settings import AssistantSettings

    sent = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.update(json.loads(request.content))
        lines = [{"message": {"content": "Gamma "}, "done": False}, {"message": {"content": "split off."}, "done": False}, {"done": True}]
        return httpx.Response(200, content="\n".join(json.dumps(line) for line in lines) + "\n")

    settings = AssistantSettings(url="http://ollama:11434", model="qwen2.5:3b", threads=2)
    async with ollama_client(handler) as client:
        pieces = [piece async for piece in ollama.chat(client, settings, "system", "facts")]
    assert pieces == ["Gamma ", "split off."]
    assert sent["model"] == "qwen2.5:3b" and sent["stream"] is True and sent["options"]["num_thread"] == 2
    assert [m["role"] for m in sent["messages"]] == ["system", "user"]


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (httpx.Response(404, json={"error": 'model "qwen2.5:3b" not found, try pulling it first'}), "not available yet"),
        (httpx.Response(500, json={"error": "out of memory"}), r"Ollama refused \(500\): out of memory"),
        (httpx.Response(200, content='{"error": "the runner stopped"}\n'), "the model failed: the runner stopped"),
    ],
)
async def test_ollama_s_refusals_are_said_in_a_few_words(response, reason):
    from grid_monitor.assistant import ollama
    from grid_monitor.assistant.settings import AssistantSettings

    settings = AssistantSettings(url="http://ollama:11434")
    async with ollama_client(lambda request: response) as client:
        with pytest.raises(ollama.AssistantError, match=reason):
            [piece async for piece in ollama.chat(client, settings, "system", "facts")]


async def test_an_unreachable_ollama_is_said_so():
    from grid_monitor.assistant import ollama
    from grid_monitor.assistant.settings import AssistantSettings

    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    async with ollama_client(handler) as client:
        with pytest.raises(ollama.AssistantError, match="cannot reach Ollama at http://nowhere:11434"):
            await ollama.warm_up(client, AssistantSettings(url="http://nowhere:11434"))


# --- settings ---------------------------------------------------------------


def test_the_assistant_is_off_without_a_url(monkeypatch):
    from grid_monitor.assistant.settings import AssistantSettings

    monkeypatch.delenv("ASSISTANT_URL", raising=False)
    assert AssistantSettings.from_env() is None
    monkeypatch.setenv("ASSISTANT_URL", "http://ollama:11434/")
    monkeypatch.setenv("ASSISTANT_THREADS", "2.5")  # the compose cpu cap, which may be fractional
    settings = AssistantSettings.from_env()
    assert (settings.url, settings.model, settings.group_s, settings.threads) == ("http://ollama:11434", "qwen2.5:3b", 5.0, 2)
    monkeypatch.setenv("ASSISTANT_GROUP_S", "soon")
    with pytest.raises(ValueError, match="ASSISTANT_GROUP_S must be a number"):
        AssistantSettings.from_env()
