"""The Islanding detection app's web API: the page's socket end to end, with the whole
server in-process. The module itself is tested beside its code, in
``modules/islanding-detection/tests/``."""

import time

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
