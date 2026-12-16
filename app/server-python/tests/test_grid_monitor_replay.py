"""The grid monitor's replay of a history, per browser: a feed that follows a browser's own run of
the grid-monitor pipeline (``grid_monitor.feeds``), the views it wakes, and the player
(``/api/player``) end to end, with the whole server in-process over the sample grid and the
synthetic history (no network)."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from pswamp_core.cim import SAMPLE_GRID, CimSettings, open_store
from pswamp_models.common import AlarmEvent, AppIdentity, PipelineClosed
from pswamp_models.pmu import PmuFrame, PmuHeader
from pswamp_modules.synthetic_history import STATIONS as SYNTHETIC_STATIONS

T0 = datetime(2025, 10, 2, tzinfo=timezone.utc)
SETTINGS = CimSettings(cim_path=SAMPLE_GRID)
LIVE_STATIONS = {"Alpha_400", "Beta_400", "Gamma_400", "Gamma_132"}
SYNTHETIC = {name for name, _, _ in SYNTHETIC_STATIONS}
APP = AppIdentity(name="islanding-detection", uuid="app-1")


# --- a replay's feed ----------------------------------------------------------


def frames(n: int, *, start: datetime = T0) -> list[PmuFrame]:
    header = PmuHeader(station=["s0", "s1"], channel=["f", "f"], measurement=["f", "f"], units=["Hz", "Hz"], data_rate=50.0)
    return [PmuFrame(mRID="t", timestamp=start + timedelta(seconds=k / 50), header=header, values=[50.0, 50.0]) for k in range(n)]


def replay_feed(views=None):
    from grid_monitor.live import GridFeed

    run = SimpleNamespace(run_id=7, sources=SimpleNamespace(source="history", live=False))
    return GridFeed("42", run=run, views=views)


def test_a_replay_starts_over_when_its_stream_does():
    from grid_monitor.live import ALARMS, Views

    views = Views(reads=lambda _client_id: feed)
    feed = replay_feed(views)
    assert feed._current("42#7.1")
    for frame in frames(50):
        feed.on_frame(frame)
    feed.handle(AlarmEvent(timestamp=T0, alarm_uuid="a1", app=APP, type="init", status="Emergency", message="an island"))
    generation = feed.window.generation

    assert not feed._current("42#7.0")  # late: an older stream
    assert not feed._current("42#8.1")  # another run of this browser
    with views.updates("9", ALARMS) as woken:
        assert feed._current("42#7.2")  # a seek: the replay starts over
        assert not woken.empty()
    assert feed.window.header is None and feed.islanding is None and feed.outages.events == []
    (alarm,) = feed.alarms.list()
    assert alarm.t_end is not None and alarm.events[-1].message == "Alarm cleared: the replay moved."
    feed.on_frame(frames(1, start=T0 + timedelta(hours=1))[0])
    assert feed.window.generation == generation + 1 and feed.window.appended == 1  # the same layout, a new generation


def test_a_window_still_filling_is_sent_without_rows_that_have_no_time(monkeypatch):
    import grid_monitor.time_window.api as api

    feed = replay_feed()
    for frame in frames(5):
        feed.on_frame(frame)
    monkeypatch.setattr(api, "feed_for", lambda _client_id: feed)
    state = api.ClientState()
    full = api.build_message(state)
    assert full.mode == "full" and full.n_samples == 1500
    assert len(full.t) == 5 and None not in full.t  # a chart's time axis is its first and last time
    feed.on_frame(frames(1, start=T0 + timedelta(seconds=1))[0])
    append = api.build_message(state)
    assert append.mode == "append" and len(append.t) == 1


def test_a_view_is_woken_by_the_feed_its_browser_reads_only():
    from grid_monitor.live import ALARMS, GridFeed, Views

    live, replay = GridFeed(), replay_feed()
    views = Views(reads=lambda client_id: replay if client_id == "1" else live)
    live._views = replay._views = views
    with views.updates("1", ALARMS) as replaying, views.updates("2", ALARMS) as on_live:
        replay._wake(ALARMS)
        assert replaying.get_nowait().topic == ALARMS and on_live.empty()
        live.nudge()
        assert on_live.get_nowait().topic is None and replaying.empty()
        views.nudge("1")  # browser 1 switched: every view of it is sent what it reads now
        assert not replaying.empty() and on_live.empty()


def test_a_replay_s_feed_status_says_so():
    feed = replay_feed()
    feed.run.status = lambda: SimpleNamespace(error=None)
    status = feed.feed_status()
    assert (status.mode, status.source, status.streaming) == ("replay", "history", False)


# --- the player, end to end -----------------------------------------------------


@pytest.fixture
def server(monkeypatch):
    """The whole server, in-memory transport, with the synthetic history among the monitor's sources."""
    monkeypatch.delenv("PSWAMP_TRANSPORT", raising=False)
    monkeypatch.delenv("PSWAMP_CIM_URL", raising=False)
    monkeypatch.setenv("GRID_MONITOR_SOURCES", "rtsim:rtsim-from-cim,history:synthetic-history")
    from fastapi.testclient import TestClient

    import server as server_module

    with TestClient(server_module.app) as client:
        yield client
    open_store(SETTINGS).reset()


def receive_until(ws, until, timeout: float = 60.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        message = ws.receive_json()
        if until(message):
            return message
    raise AssertionError("no such message in time")


def stations(message: dict) -> set[str]:
    return {channel["station"] for channel in message["catalogue"]}


def test_a_browser_replays_a_history_while_another_stays_on_the_live_grid(server):
    mine, theirs = "6101", "6102"
    command = lambda name, **body: server.post(f"/api/player/{name}?client_id={mine}", **body)  # noqa: E731
    with (
        server.websocket_connect(f"/api/player/ws?client_id={mine}") as player,
        server.websocket_connect(f"/api/time-window/ws?client_id={mine}") as my_window,
    ):
        state = player.receive_json()["player"]
        assert (state["mode"], state["source"], state["sources"]) == ("live", "rtsim", ["rtsim", "history"])
        assert stations(receive_until(my_window, lambda m: m["mode"] == "full")) == LIVE_STATIONS

        assert command("source", json={"name": "history"}).status_code == 200
        state = receive_until(player, lambda m: m["player"]["mode"] == "replay")["player"]
        assert state["source"] == "history" and state["paused"]
        # A day in, clear of the gap the synthetic history has at its start; five times real time.
        assert command("seek", json={"at": "2025-10-02T00:00:00Z"}).status_code == 200
        assert command("speed", json={"speed": 5}).status_code == 200
        assert command("play").status_code == 200

        full = receive_until(my_window, lambda m: m["mode"] == "full" and stations(m) == SYNTHETIC)
        assert {c["measurement"] for c in full["channels"]} == {"f"}
        receive_until(my_window, lambda m: m["mode"] == "append" and m["t"])  # the replay plays

        # Everyone else is still on the live grid; this browser's other panels show its replay.
        assert {c["station"] for c in server.get(f"/api/time-window/channels?client_id={theirs}").json()["channels"]} == LIVE_STATIONS
        assert {c["station"] for c in server.get(f"/api/time-window/channels?client_id={mine}").json()["channels"]} == SYNTHETIC
        with server.websocket_connect(f"/api/app-status/ws?client_id={mine}") as status:
            feed = receive_until(status, lambda m: m["feed"]["mode"] == "replay")["feed"]
        assert feed["source"] == "history"
        with server.websocket_connect(f"/api/app-status/ws?client_id={theirs}") as status:
            assert status.receive_json()["feed"]["mode"] == "live"

        # The detector of this browser's run assesses the replay once its 10 s window has filled.
        with server.websocket_connect(f"/api/islanding/ws?client_id={mine}") as islanding:
            assessed = receive_until(islanding, lambda m: m["islanding"] is not None)["islanding"]
        assessed_stations = {s for island in assessed["islands"] for s in island["stations"]}
        assert assessed_stations and assessed_stations <= SYNTHETIC

        # A selection by measurement holds across the switch back.
        assert server.post(f"/api/time-window/selection?client_id={mine}", json={"measurement": "f"}).status_code == 200
        assert command("source", json={"name": "rtsim"}).status_code == 200
        receive_until(player, lambda m: m["player"]["mode"] == "live")
        back = receive_until(my_window, lambda m: m["mode"] == "full" and stations(m) == LIVE_STATIONS)
        assert {c["measurement"] for c in back["channels"]} == {"f"} and len(back["channels"]) == len(LIVE_STATIONS)


def test_a_selection_is_channels_or_a_measurement(server):
    with server.websocket_connect("/api/time-window/ws?client_id=6103") as ws:
        ws.receive_json()
        both = server.post("/api/time-window/selection?client_id=6103", json={"channels": [0], "measurement": "f"})
        neither = server.post("/api/time-window/selection?client_id=6103", json={})
        assert both.status_code == neither.status_code == 422


def test_the_player_needs_its_socket(server):
    assert server.post("/api/player/play?client_id=6199").status_code == 404


async def test_a_replay_s_feed_ends_with_its_run_and_not_another_s():
    feed = replay_feed()
    closed = PipelineClosed(timestamp=T0, reason="idle")

    async def subscription(*messages):
        for message in messages:
            yield message
        await asyncio.Event().wait()  # a subscription never ends by itself

    another = asyncio.ensure_future(feed._results(subscription(("42#6.3", closed))))
    await asyncio.sleep(0.05)
    assert not another.done()  # an older run of this browser closed: not this feed's
    another.cancel()
    await asyncio.wait_for(feed._results(subscription(("42#6.3", closed), ("42#7.3", closed))), 1.0)
