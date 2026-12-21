"""The Islanding detection app's web API: the page's socket end to end, with the whole
server in-process. The module itself is tested beside its code, in
``modules/islanding-detection/tests/``."""

import asyncio
import time
from datetime import timedelta

import pytest


@pytest.fixture
def server(monkeypatch):
    """The whole server, in-memory transport: the module is hosted in-process."""
    monkeypatch.delenv("PSWAMP_TRANSPORT", raising=False)
    from fastapi.testclient import TestClient

    import server as server_module

    with TestClient(server_module.app) as client:
        yield client


def receive_until(ws, until, timeout: float, what: str) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = ws.receive_json()
        if until(state):
            return state
    raise AssertionError(f"{what} within {timeout:.0f} s")


def test_the_page_s_socket_gets_results(server):
    # The module publishes nothing until its 10 s window has filled, and the live feed runs
    # at real time; before that, the simulation's engine (a process of its own) has to start,
    # which on Windows, where a process is spawned rather than forked, took close to 30 s.
    # A following run's status does not say when the first frame came, so one deadline
    # covers both.
    with server.websocket_connect("/api/islanding-detection/ws?client_id=4242") as ws:
        state = receive_until(ws, lambda s: s["result"] is not None, 120, "no result")
    assert state["result"]["app"]["name"] == "islanding-detection"
    assert isinstance(state["result"]["result"]["islands"], list)


async def test_what_the_module_said_before_a_seek_or_a_switch_is_not_shown_after_it():
    from islanding_detection.api import state_message

    from pswamp_core.pipeline import Pipeline, PipelineRun
    from pswamp_core.sources import SourceSet
    from pswamp_core.transport import InMemoryTransport
    from pswamp_models.common import AlarmEvent, AppIdentity
    from pswamp_models.islanding_detection import IslandingDetectionBody, IslandingDetectionResult
    from pswamp_models.player import SeekCommand, SwitchSourceCommand
    from pswamp_modules.islanding_detection import IslandingDetectionModule
    from pswamp_modules.synthetic_history import SyntheticHistory

    async def until(condition):
        async with asyncio.timeout(10):
            while not condition():
                await asyncio.sleep(0.01)

    # The module is not hosted: what it says is published here, as a worker would.
    pipeline = Pipeline(
        "app", lambda: SourceSet([SyntheticHistory("a"), SyntheticHistory("b")]), modules=(IslandingDetectionModule,)
    )
    transport = InMemoryTransport()
    run = PipelineRun("42", pipeline, transport)
    await run.start()
    try:
        await until(lambda: run.frame is not None)
        start = run.frame.timestamp
        who = AppIdentity(name="islanding-detection", uuid="1")
        body = IslandingDetectionBody(header_id="h", islands=[], main_mean_freq=None, unassigned=[], status="Emergency")

        async def module_says() -> None:
            result = IslandingDetectionResult(timestamp=start, app=who, parameters={}, result=body)
            alarm = AlarmEvent(timestamp=start, alarm_uuid="a1", app=who, type="init", status="Emergency", message="an island")
            for message in (alarm, result):
                await transport.publish(message, app="app", key=str(run.stream_key))
            await until(lambda: state_message(run).result is not None and state_message(run).alarm is not None)

        await module_says()
        for command in (SeekCommand(at=start + timedelta(hours=1)), SwitchSourceCommand(source="b")):
            stream = run.stream_key.stream
            run.dispatch(command)
            await until(lambda: run.stream_key.stream > stream)  # noqa: B023
            state = state_message(run)
            assert state.result is None and state.alarm is None
            await module_says()  # about what is shown now, so shown
        assert state_message(run).player.source == "b"
    finally:
        await run.stop()
