"""The grid monitor's replay of a history, per browser: a feed that follows a browser's own run of
the grid-monitor pipeline (``grid_monitor.feeds``), the views it wakes, and the player
(``/api/player``) end to end, with the whole server in-process over the sample grid and the
synthetic history (no network)."""

from __future__ import annotations

import asyncio
import contextlib
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from pswamp_core.cim import SAMPLE_GRID, CimSettings, open_store
from pswamp_core.keys import StreamKey
from pswamp_models.common import AlarmEvent, AppIdentity, PipelineClosed
from pswamp_models.islanding_detection import IslandingDetectionBody, IslandingDetectionResult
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


def islanding_result(status: str, t: datetime) -> IslandingDetectionResult:
    body = IslandingDetectionBody(header_id="another layout", islands=[], main_mean_freq=None, unassigned=[], status=status)
    return IslandingDetectionResult(timestamp=t, app=APP, parameters={}, result=body)


def alarm(kind: str, t: datetime, uuid: str = "a1") -> AlarmEvent:
    return AlarmEvent(timestamp=t, alarm_uuid=uuid, app=APP, type=kind, status="Emergency", message=kind)


def test_a_seek_back_leaves_no_status_and_closes_an_alarm_once():
    feed = replay_feed()
    assert feed._current("42#7.1")
    for frame in frames(50):
        feed.on_frame(frame)
    feed.handle(alarm("init", T0))
    feed.handle(islanding_result("Emergency", T0))
    assert [row.status for row in feed.statuses()] == ["Emergency"]
    last_played = feed.now()

    an_hour_before = T0 - timedelta(hours=1)
    assert feed._current("42#7.2")
    assert feed.statuses() == []  # the module has said nothing of what comes next
    assert not feed._header.is_set()  # nor is there a layout to list the channels of
    feed.on_frame(frames(1, start=an_hour_before)[0])
    feed.handle(alarm("not_critical", an_hour_before))  # the module's own clearing, after its reset
    (closed,) = feed.alarms.list()
    assert closed.t_start <= closed.t_end == last_played
    assert [event.type for event in closed.events] == ["init", "not_critical"]


def test_the_clearing_of_an_alarm_of_another_history_is_not_an_alarm_of_this_one():
    feed = replay_feed()
    feed.handle(alarm("not_critical", T0))  # raised before this feed, while the run was on another history
    assert feed.alarms.list() == []
    feed.handle(alarm("init", T0))
    feed.handle(alarm("not_critical", T0 + timedelta(seconds=1)))
    assert [a.status for a in feed.alarms.list()] == ["not_critical"]


def test_an_operator_s_action_on_a_replay_is_at_the_instant_played():
    feed = replay_feed()
    for frame in frames(51):
        feed.on_frame(frame)
    feed.handle(alarm("init", T0))
    assert feed.alarms.annotate("a1", "acknowledge", "seen", feed.now())
    assert feed.alarms.list()[0].events[-1].t == T0.timestamp() + 1
    feed._stream = 1
    feed._current("42#7.2")  # a seek back: what is written to the old alarm now still comes last in its log
    feed.on_frame(frames(1, start=T0 - timedelta(hours=1))[0])
    assert feed.alarms.annotate("a1", "user_message", "a note", feed.now())
    times = [event.t for event in feed.alarms.list()[0].events]
    assert times == sorted(times)


def test_the_modules_of_a_paused_replay_are_not_stale(monkeypatch):
    import grid_monitor.live as live

    replay, live_feed = replay_feed(), live.GridFeed()
    for feed in (replay, live_feed):
        for frame in frames(50):
            feed.on_frame(frame)
        feed.handle(islanding_result("OK", T0 + timedelta(seconds=0.9)))
    clock = live.time.time() + 60
    monkeypatch.setattr(live, "time", SimpleNamespace(time=lambda: clock))
    assert [row.stale for row in live_feed.statuses()] == [True]
    assert [row.stale for row in replay.statuses()] == [False]
    replay.on_frame(frames(1, start=T0 + timedelta(seconds=5))[0])  # it played on, and the module said nothing
    assert [row.stale for row in replay.statuses()] == [True]


async def test_the_frame_a_replay_starts_from_is_not_counted_twice():
    """A paused run's frame may still be on its way over Kafka when its feed is seeded with it."""
    feed, played = replay_feed(), frames(3)

    async def subscription(stream: int, *arriving):
        for frame in arriving:
            yield f"42#7.{stream}", frame

    feed.seed(played[0], 1)
    await feed._frames(subscription(1, *played))
    assert feed.window.snapshot([])[0].tolist() == [frame.timestamp.timestamp() for frame in played]
    await feed._frames(subscription(2, played[0]))  # the same instant again, sought to: another stream
    assert feed.window.appended == 1


def test_a_window_backfilled_holds_what_came_before_it_then_what_it_held():
    from grid_monitor.window import MeasurementWindow

    window = MeasurementWindow(1.0)  # 50 rows
    late = frames(5, start=T0 + timedelta(seconds=10))
    for frame in late:
        window.append(frame)
    generation = window.generation
    other = PmuHeader(station=["r0"], channel=["f"], measurement=["f"], units=["Hz"], data_rate=50.0)
    stray = frames(1, start=T0)[0].model_copy(update={"header": other, "values": [49.0]})
    before = frames(60, start=T0 + timedelta(seconds=8))  # 1.2 s, the last rows overlapping what it holds

    assert window.backfill([stray, *before])
    times = window.snapshot([0])[0]
    assert window.generation == generation + 1  # a reader is sent it whole
    assert len(times) == 50 and (times[1:] > times[:-1]).all()  # oldest first, overlap dropped
    assert times[-5:].tolist() == [frame.timestamp.timestamp() for frame in late]
    assert not window.backfill(frames(3, start=T0 + timedelta(seconds=11)))  # nothing older than it holds
    assert window.generation == generation + 1


class _History:
    """A replayed history's reader: what ``read`` was asked, and the frames it gives (once ``gate``
    is set, when given one)."""

    def __init__(self, gate: threading.Event | None = None):
        self.asked: list[tuple[datetime, datetime]] = []
        self.gate = gate

    def read(self, start, end):
        self.asked.append((start, end))
        if self.gate is not None:
            self.gate.wait(10)
        return [frame for frame in frames(3000) if start <= frame.timestamp < end]


async def test_a_seek_fills_the_window_with_the_seconds_before_it(monkeypatch):
    """As a past time's window is: full at once, not one point growing."""
    import grid_monitor.time_window.api as api

    feed, history = replay_feed(), _History()
    feed._reader = history
    monkeypatch.setattr(api, "feed_for", lambda _client_id: feed)
    state = api.ClientState()
    sought = T0 + timedelta(seconds=40)
    assert feed._current("42#7.1")
    feed.on_frame(frames(1, start=sought)[0])
    feed.on_frame(frames(1, start=sought + timedelta(seconds=0.02))[0])
    assert api.build_message(state) is None  # held: not one point first, then the window
    await feed._backfilling

    assert history.asked == [(sought - timedelta(seconds=30), sought)]
    times = feed.window.snapshot([])[0]
    assert len(times) == 1500 and times[-1] == (sought + timedelta(seconds=0.02)).timestamp()
    assert (times[1:] > times[:-1]).all()
    message = api.build_message(state)
    assert message.mode == "full" and len(message.t) == 1500


def test_a_replay_reads_the_seconds_before_it_from_the_history_it_plays(monkeypatch):
    """The reader is the replayed source, by its name: not a part of the past (``[past]``)."""
    monkeypatch.setenv("GRID_MONITOR_SOURCES", "rtsim:rtsim-from-cim,history:synthetic-history")
    reader = replay_feed()._history_reader()
    assert reader is not None and reader.kind == "history"


async def test_a_slow_read_shows_what_is_played_then_puts_the_seconds_before_it_in(monkeypatch):
    import grid_monitor.live as live

    monkeypatch.setattr(live, "HOLD_SECONDS", 0.05)
    gate = threading.Event()
    feed = replay_feed()
    feed._reader = _History(gate)
    sought = T0 + timedelta(seconds=40)
    assert feed._current("42#7.1")
    feed.on_frame(frames(1, start=sought)[0])
    await asyncio.sleep(0.2)
    assert feed.window.appended == 1  # shown, past the hold
    generation = feed.window.generation
    gate.set()
    await feed._backfilling
    assert feed.window.generation == generation + 1 and feed.window.snapshot([])[0][-1] == sought.timestamp()
    assert len(feed.window.snapshot([])[0]) == 1500


async def test_a_backfill_of_where_the_replay_was_is_dropped():
    feed = replay_feed()
    feed._reader = _History()
    assert feed._current("42#7.1")
    feed.on_frame(frames(1, start=T0 + timedelta(seconds=40))[0])
    reading = feed._backfilling
    assert feed._current("42#7.2")  # sought again before the read came back
    assert reading.cancelled() or reading.cancelling()
    feed.on_frame(frames(1, start=T0 + timedelta(seconds=50))[0])
    await feed._backfilling
    times = feed.window.snapshot([])[0]  # the 30 s before 50 s, and the frame played; none of 10 to 40 s
    assert times[0] > (T0 + timedelta(seconds=20)).timestamp() and times[-1] == (T0 + timedelta(seconds=50)).timestamp()


async def test_a_replay_from_its_start_has_nothing_before_it_to_fill():
    feed = replay_feed()
    feed._reader = _History()
    assert feed._current("42#7.1")
    feed.on_frame(frames(1)[0])
    await feed._backfilling
    assert feed.window.appended == 1 and feed.window.snapshot([])[0][0] == T0.timestamp()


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


def test_a_view_keeps_the_channels_it_chose_when_the_replay_moves(monkeypatch):
    """A seek, a step back or a loop starts the window over with the same columns; another layout has others."""
    import grid_monitor.time_window.api as api

    feed = replay_feed()
    monkeypatch.setattr(api, "feed_for", lambda _client_id: feed)
    shown = lambda message: [channel.station for channel in message.channels]  # noqa: E731
    assert feed._current("42#7.1")
    for frame in frames(5):
        feed.on_frame(frame)
    state = api.ClientState()
    assert shown(api.build_message(state)) == ["s0", "s1"]
    with api.SESSIONS.registered("42", state):
        asyncio.run(api.select_channels("42", api.ChannelSelection(channels=[1])))
    assert shown(api.build_message(state)) == ["s1"]

    assert feed._current("42#7.2")  # a step back
    feed.on_frame(frames(1)[0])
    moved = api.build_message(state)
    assert moved.mode == "full" and shown(moved) == ["s1"] and len(moved.t) == 1

    assert feed._current("42#7.3")  # a seek to where there is no data, and one back
    assert api.build_message(state).channels == []
    feed.on_frame(frames(1)[0])
    assert shown(api.build_message(state)) == ["s1"]

    other = PmuHeader(station=["r0", "r1"], channel=["f", "f"], measurement=["f", "f"], units=["Hz", "Hz"], data_rate=50.0)
    feed.on_frame(frames(1)[0].model_copy(update={"header": other}))
    assert shown(api.build_message(state)) == ["r0", "r1"]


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


class Run:
    """A browser's run, as ``Feeds`` reads it: on a history, at a stream, stopped or not."""

    key, run_id, frame, router = "42", 7, None, SimpleNamespace(last_frame=None)

    def __init__(self, source: str) -> None:
        self.sources = SimpleNamespace(source=source, live=False)
        self.stream, self.error, self.ended = 1, None, False

    @property
    def stream_key(self) -> StreamKey:
        return StreamKey(self.key, self.run_id, self.stream)

    def status(self):
        return SimpleNamespace(error=self.error, ended=self.ended)


@contextlib.asynccontextmanager
async def replaying(monkeypatch, run: Run):
    """``Feeds`` over ``run``, whose feeds hear nothing but what the test gives them, as every panel reads it."""
    import grid_monitor.phasors.api as phasors
    import grid_monitor.time_window.api as time_window
    from grid_monitor.feeds import Feeds
    from grid_monitor.live import GridFeed, Views

    async def follow(_feed):
        await asyncio.Event().wait()

    monkeypatch.setattr(GridFeed, "follow", follow)
    views = Views()
    feeds = Feeds(SimpleNamespace(peek=lambda _client_id: run), GridFeed(), views)
    views.reads = feeds.peek
    for api in (time_window, phasors):
        monkeypatch.setattr(api, "feed_for", feeds.of)
    try:
        yield feeds
    finally:
        await feeds.close()


async def test_a_history_that_cannot_be_opened_is_not_shown_as_the_one_before_it(monkeypatch):
    import grid_monitor.phasors.api as phasors
    import grid_monitor.time_window.api as time_window

    run = Run("history")
    async with replaying(monkeypatch, run) as feeds:
        before, view = feeds.of("42"), time_window.ClientState(measurement="f")
        for frame in frames(5):
            before.on_frame(frame)
        assert len(time_window.build_message(view, "42").t) == 5

        run.sources.source, run.error = "broken", "broken: ConnectError"  # nothing reaches the transport to say so
        assert feeds.of("42") is not before and feeds.of("42") is feeds.of("42")
        empty = time_window.build_message(view, "42")
        assert (empty.mode, empty.t, empty.series, empty.channels, empty.catalogue) == ("full", [], [], [], [])
        assert time_window.build_message(view, "42") is None  # said once
        assert phasors.snapshot_message("42").phasors == []

        feeds.of("42").on_frame(frames(1)[0])  # it is back: the view's measurement still holds
        full = time_window.build_message(view, "42")
        assert full.mode == "full" and len(full.channels) == 2 and len(full.t) == 1


async def test_a_seek_that_finds_nothing_clears_the_replay(monkeypatch):
    import grid_monitor.time_window.api as time_window

    run = Run("history")
    async with replaying(monkeypatch, run) as feeds:
        feed, view = feeds.of("42"), time_window.ClientState()
        for frame in frames(5):
            feed.on_frame(frame)
        time_window.build_message(view, "42")

        run.stream = 2  # a seek, its first frame on the way: what is shown stays until it comes
        assert feeds.of("42").window.appended == 5 and time_window.build_message(view, "42") is None
        run.ended = True  # there was none
        assert time_window.build_message(view, "42").channels == []
        assert feeds.of("42") is feed and feed.window.header is None

        assert feed._current("42#7.2")  # a frame that was only late is still this stream's
        feed.on_frame(frames(1)[0])
        assert feeds.of("42").window.appended == 1

        for frame in frames(5):
            feed.on_frame(frame)
        assert feeds.of("42").window.appended == 6  # played to its end, or failed there: it stays on screen


async def test_a_follower_that_fails_waits_before_it_follows_again_and_keeps_what_it_has(monkeypatch):
    import grid_monitor.feeds as feeds_module
    from grid_monitor.live import GridFeed

    run, follows, again = Run("history"), 0, asyncio.Event()
    async with replaying(monkeypatch, run) as feeds:

        async def fails_twice(_feed):
            nonlocal follows
            follows += 1
            if follows < 3:
                raise ConnectionError("the broker is away")
            again.set()
            await asyncio.Event().wait()

        monkeypatch.setattr(GridFeed, "follow", fails_twice)
        monkeypatch.setattr(feeds_module, "RESTART_S", 0.05)
        feed = feeds.of("42")
        feed.on_frame(frames(1)[0])
        for _ in range(20):  # every view asks, as they do all the time
            assert feeds.of("42") is feed
            await asyncio.sleep(0)
        assert follows == 1
        await asyncio.wait_for(again.wait(), 5)
        assert feeds.of("42") is feed and feed.window.appended == 1


async def test_the_player_says_when_a_replay_is_of_another_grid(monkeypatch):
    import grid_monitor.player.api as player

    def of_grid(reference: str | None) -> PmuFrame:
        frame = frames(1)[0]
        return frame.model_copy(update={"header": frame.header.model_copy(update={"cimReferenceId": reference})})

    async with replaying(monkeypatch, Run("history")) as feeds:
        monkeypatch.setattr(player, "feed_for", feeds.of)
        monkeypatch.setattr(player, "LIVE", feeds._live)
        replay = feeds.of("42")
        assert not player.other_grid("42")  # neither has a frame
        replay.on_frame(of_grid("a"))
        feeds._live.on_frame(of_grid(None))  # the live frames name no grid until the graph is read
        assert not player.other_grid("42")
        feeds._live.on_frame(of_grid("b"))
        assert player.other_grid("42")
        replay.on_frame(of_grid("b"))
        assert not player.other_grid("42")


def test_a_replay_s_feed_status_says_so():
    feed = replay_feed()
    feed.run.status = lambda: SimpleNamespace(error=None)
    status = feed.feed_status()
    assert (status.mode, status.source, status.streaming) == ("replay", "history", False)


# --- the player, end to end -----------------------------------------------------


@contextlib.contextmanager
def whole_server(monkeypatch, sources: str):
    """The whole server, in-memory transport, with the monitor's ``sources``."""
    monkeypatch.delenv("PSWAMP_TRANSPORT", raising=False)
    monkeypatch.delenv("PSWAMP_CIM_URL", raising=False)
    monkeypatch.setenv("GRID_MONITOR_SOURCES", sources)
    from fastapi.testclient import TestClient

    import server as server_module

    with TestClient(server_module.app) as client:
        yield client
    open_store(SETTINGS).reset()


@pytest.fixture
def server(monkeypatch):
    """The synthetic history among the monitor's sources."""
    with whole_server(monkeypatch, "rtsim:rtsim-from-cim,history:synthetic-history") as client:
        yield client


@pytest.fixture
def server_with_a_broken_history(monkeypatch):
    """The same, and a remote history whose service is down."""
    monkeypatch.setenv("BROKEN_URL", "http://127.0.0.1:9")
    with whole_server(monkeypatch, "rtsim:rtsim-from-cim,history:synthetic-history,broken:remote-history") as client:
        yield client


def receive_until(ws, until, timeout: float = 60.0) -> dict:
    """The first message ``until`` accepts. Read in a thread: a socket that goes quiet blocks its reader,
    and must fail the test rather than hang it."""
    found: list[dict] = []

    def read() -> None:
        with contextlib.suppress(Exception):  # the socket closed, on the way out of a failed test
            while not found:
                message = ws.receive_json()
                if until(message):
                    found.append(message)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(timeout)
    if not found:
        raise AssertionError("no such message in time")
    return found[0]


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


def test_a_history_that_is_down_leaves_no_live_data_on_screen(server_with_a_broken_history):
    server, mine = server_with_a_broken_history, "6104"
    source = lambda name: server.post(f"/api/player/source?client_id={mine}", json={"name": name})  # noqa: E731
    with (
        server.websocket_connect(f"/api/player/ws?client_id={mine}") as player,
        server.websocket_connect(f"/api/time-window/ws?client_id={mine}") as window,
        server.websocket_connect(f"/api/phasors/ws?client_id={mine}") as phasors,
    ):
        receive_until(window, lambda m: m["mode"] == "full" and stations(m) == LIVE_STATIONS)
        receive_until(phasors, lambda m: m["phasors"])

        assert source("broken").status_code == 200
        assert receive_until(player, lambda m: m["player"]["error"])["player"]["source"] == "broken"
        assert receive_until(window, lambda m: m["mode"] == "full", 10)["channels"] == []
        receive_until(phasors, lambda m: not m["phasors"], 10)

        assert source("rtsim").status_code == 200
        receive_until(window, lambda m: m["mode"] == "full" and stations(m) == LIVE_STATIONS, 10)
        receive_until(phasors, lambda m: m["phasors"], 10)


def test_the_islanding_detection_page_says_it_shows_a_replay_and_can_leave_it(server):
    """The page shares the monitor's run, so it holds it alone once the monitor is closed, and steers it."""
    mine = "6105"
    with server.websocket_connect(f"/api/player/ws?client_id={mine}") as player:
        player.receive_json()
        assert server.post(f"/api/player/source?client_id={mine}", json={"name": "history"}).status_code == 200
        receive_until(player, lambda m: m["player"]["mode"] == "replay")
        page = server.websocket_connect(f"/api/islanding-detection/ws?client_id={mine}")
        with page as ws:
            state = receive_until(ws, lambda m: m["player"]["mode"] == "replay")["player"]
            assert state["source"] == "history" and state["sources"] == ["rtsim", "history"] and state["cursor"]
            player.close()
            assert server.post(f"/api/player/source?client_id={mine}", json={"name": "rtsim"}).status_code == 200
            receive_until(ws, lambda m: m["player"]["mode"] == "live", 10)


def test_a_selection_is_channels_or_a_measurement(server):
    with server.websocket_connect("/api/time-window/ws?client_id=6103") as ws:
        ws.receive_json()
        both = server.post("/api/time-window/selection?client_id=6103", json={"channels": [0], "measurement": "f"})
        neither = server.post("/api/time-window/selection?client_id=6103", json={})
        assert both.status_code == neither.status_code == 422


def test_a_selection_of_a_measurement_nothing_has_is_refused(server):
    with server.websocket_connect("/api/time-window/ws?client_id=6106") as ws:
        receive_until(ws, lambda m: m["channels"])
        select = lambda name: server.post("/api/time-window/selection?client_id=6106", json={"measurement": name})  # noqa: E731
        assert select("bogus").status_code == select("").status_code == 422
        assert select("V_Magnitude").status_code == 200  # and the view is as it was, until a good one
        shown = receive_until(ws, lambda m: m["mode"] == "full")["channels"]
        assert {channel["measurement"] for channel in shown} == {"V_Magnitude"}


def test_past_the_cap_a_browser_is_refused_a_player_and_still_sees_the_live_grid(server, monkeypatch):
    from starlette.websockets import WebSocketDisconnect

    from grid_monitor import REGISTRY

    monkeypatch.setattr(REGISTRY, "max_runs", 1)
    with server.websocket_connect("/api/player/ws?client_id=6107") as first:
        assert first.receive_json()["player"]["mode"] == "live"
        with server.websocket_connect("/api/player/ws?client_id=6108") as refused:
            with pytest.raises(WebSocketDisconnect) as closed:
                refused.receive_json()
        assert closed.value.code == 1013  # which the client takes as final, and says why
        with server.websocket_connect("/api/time-window/ws?client_id=6108") as window:
            assert stations(receive_until(window, lambda m: m["channels"])) == LIVE_STATIONS
        assert server.post("/api/player/source?client_id=6108", json={"name": "history"}).status_code == 404


def test_an_alarm_of_a_replay_is_its_browser_s_alone(server):
    from grid_monitor.feeds import feed_for
    from grid_monitor.live import LIVE

    mine, theirs = "6109", "6110"
    act = lambda who: server.post(f"/api/islanding/alarms/a1/acknowledge?client_id={who}").status_code  # noqa: E731
    status = lambda feed: [a.status for a in feed.alarms.list() if a.uuid == "a1"]  # noqa: E731
    with server.websocket_connect(f"/api/player/ws?client_id={mine}") as player:
        player.receive_json()
        assert server.post(f"/api/player/source?client_id={mine}", json={"name": "history"}).status_code == 200
        receive_until(player, lambda m: m["player"]["mode"] == "replay")
        replay = server.portal.call(feed_for, mine)
        assert replay is not LIVE
        # The same alarm id in both lists, which is the worst case: each browser acts on its own.
        for feed in (replay, LIVE):
            server.portal.call(feed.handle, alarm("init", T0))
        assert act(mine) == 200
        assert (status(replay), status(LIVE)) == (["acknowledged"], ["unseen"])
        assert act(theirs) == 200
        assert status(LIVE) == ["acknowledged"]
        with server.websocket_connect(f"/api/islanding/ws?client_id={mine}") as islanding:
            (shown,) = islanding.receive_json()["alarms"]["alarms"]
        assert shown["events"][-1]["t"] < datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()  # the replay's time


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
