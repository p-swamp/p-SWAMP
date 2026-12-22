"""The grid, as the grid monitor's panels see it: a ``GridFeed`` follows one run of the grid-monitor
pipeline, and ``LIVE`` is the one that follows the shared run of the simulation, for the whole process.

**There is one grid and one simulation of it** (``pipelines/grid-monitor.toml``), so ``LIVE`` holds one
of everything, and every client on it sees the same: the measurement window, the islands, the alarm
list, the outage log and the modules' statuses. The pipeline is served by the islanding detection app,
whose lifespan starts the shared run; a feed only reads its run off the transport, as a module would
(and as ``cim_live`` does): its frames on one subscription, which may drop the oldest when the loop is
busy, and its results on another, which drops nothing. A browser that replays a history reads a feed
of its own instead, which follows its run (``feeds.FEEDS``).

Everything runs on the event loop. A panel reads its browser's feed directly, on its own ticker
(``serve_ticks``), or wakes on what it listens for (``VIEWS.updates``, then ``serve_updates``). An
alarm is everyone's who reads its feed, so a change to it wakes every view of that feed.

**On the live grid, an operator's action on an alarm is a message too** (``AlarmAction``): ``act``
publishes it on the shared run, and the alarm list changes when it is heard back, as for a module's
``AlarmEvent``. So the live list is only ever changed by what is on the run, and the pipeline's
``records`` recorder keeps every step of an alarm's life, the operators' included (ADR-019). A replay's
alarms are its browser's alone and are not recorded: an action on one is applied to its feed at once
(``AlarmStore.annotate``, then ``nudge``).

**The live alarm list survives a restart.** Before it reads the run, ``LIVE`` replays the alarms and
actions ``records`` kept over the last ``RESTORE_HOURS`` (``restore``). The modules that raised the
open ones are gone with the old run, so each is cleared when its module is next heard from, as for a
module restarted while the server ran.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import get_args

from fastapi import WebSocket
from shared import app_pipeline, get_logger, read_client_id, refuse_socket, transport

from pswamp_core.keys import StreamKey
from pswamp_core.pipeline import PipelineRun, live_key
from pswamp_core.subscription import Overflow
from pswamp_models.common import AlarmAction, AlarmActionType
from pswamp_models.common import AlarmEvent as AlarmMessage
from pswamp_models.common import AppStatus as ModuleStatus
from pswamp_models.common import PipelineClosed, ResultEnvelope
from pswamp_models.islanding_detection import IslandingDetectionResult
from pswamp_models.line_outage import LineOutageResult, MeasuredCurrent
from pswamp_models.mode_bank import ModeBankResult
from pswamp_models.n4sid import ModeEstimationResult
from pswamp_models.player import PlayerStatus
from pswamp_models.pmu import PmuFrame
from pswamp_web.pump import Event, offer
from pswamp_web.stores import STALE_AFTER, AlarmStore
from pswamp_web.wire import Alarm, AppStatus, FeedStatus, IslandingResult, LineOutageLog, OscillationState

from .folds import Oscillations, fold_bank, fold_estimate, fold_islanding, fold_outages, island_of
from .topology import Topology, read_topology
from .window import MeasurementWindow

logger = get_logger("grid-monitor")

#: The live grid's pipeline, read here only for where its run is: it is served by the islanding app.
PIPELINE = app_pipeline("grid-monitor")
_LIVE = PIPELINE.live_sources()
if len(_LIVE) != 1:
    raise RuntimeError(f"{PIPELINE.app} must have exactly one live source, the grid's simulation; it has {_LIVE}")
SOURCE = _LIVE[0]
KEY = live_key(SOURCE)

#: Seconds of every column the window keeps: what the measurement panels plot.
WINDOW_SECONDS = 30
#: Frames the follower may fall behind by before the oldest are dropped: 10 s at 50 Hz.
FRAME_BACKLOG = 500
#: How long a replay's first frames are held while the seconds before them are read (``_backfill``):
#: past it they are shown, and the seconds before put in when they come.
HOLD_SECONDS = 1.0
#: A feed that has sent nothing for this long is not streaming.
STREAMING_WITHIN = 2.0
#: The parts of the live grid's past (ADR-019), each held by the source the pipeline's ``[past]``
#: names (``pipelines/grid-monitor.toml``), or ``GRID_MONITOR_PAST_<PART>``: a recorder, or any other
#: history (a remote one, over ClickHouse), read alike. The alarms and the operators' actions on them:
RECORDS = "records"
#: The modules' results:
RESULTS = "results"
#: The grid's frames, for a past time. Opt-in (``docker-compose.recording.yml`` names a recorder of
#: them): without it the monitor has no past measurements.
FRAMES = "frames"
#: The topics it keeps that make up the alarm list.
ALARM_TOPICS = (AlarmMessage.topic_name(), AlarmAction.topic_name())
#: How far back the alarm list is restored from ``RECORDS`` when the server starts; older alarms
#: are read on demand (``alarm_history``).
RESTORE_HOURS = 24.0

# What wakes a view.
ISLANDING, ALARMS, LINE_OUTAGE, OSCILLATIONS = "islanding", "alarms", "line_outage", "oscillations"

#: What a module's result body may say in its ``status`` for the Status panel to show it.
MODULE_STATUSES = frozenset(get_args(ModuleStatus))

#: The dashboard (the client's route ``/<slug>``) that shows a module, by the class of its results. The
#: server decides it from what the module publishes, so a module knows nothing of the GUI. A module
#: whose results are not here has no dashboard.
DASHBOARDS: dict[type, str] = {
    IslandingDetectionResult: "islanding",
    LineOutageResult: "line-outage",
    ModeEstimationResult: "oscillations",
    ModeBankResult: "oscillations",
}


@dataclass
class _Status:
    app_name: str
    status: str
    t: float
    received_at: float


def history_source(part: str):
    """The source holding ``part`` of the past (``RECORDS``, ``RESULTS``, ``FRAMES``), built alone as
    a reader, not a run; ``None`` when the pipeline names none."""
    return PIPELINE.sources.build_past(part)  # type: ignore[attr-defined]


def named_history(name: str):
    """The pipeline's history source ``name``, built alone as a reader (the one a browser replays, to
    draw what it holds); ``None`` when the pipeline has no history of that name."""
    try:
        source = PIPELINE.sources.build(name)  # type: ignore[attr-defined]
    except KeyError:
        return None
    return source if source.kind == "history" else None


def past_source_name(part: str) -> str | None:
    """The name of the source holding ``part`` of the past, for a message; ``None`` for none."""
    return PIPELINE.sources.past_source(part)  # type: ignore[attr-defined]


class Views:
    """Every open event-driven view, by its browser, and what wakes it.

    What: a view listens for topics (``updates``); a feed wakes the views of the browsers that read
    it (``wake``); a browser's views are all woken when what it reads changes (``nudge``).
    Why not on each feed: a browser moves between feeds (live, its replay) while its views stay open,
    so a view is the browser's, and which feed it hears is asked at each wake (``reads``).
    """

    def __init__(self, reads: Callable[[str], GridFeed] | None = None) -> None:
        self._views: list[tuple[str, asyncio.Queue, frozenset[str]]] = []
        #: The feed a browser reads, by its client id. ``feeds.py`` sets it to ``FEEDS.peek``; until
        #: then every browser reads ``LIVE``.
        self.reads: Callable[[str], GridFeed] = reads or (lambda _client_id: LIVE)

    @contextlib.contextmanager
    def updates(self, client_id: str, *topics: str, maxsize: int = 64) -> Iterator[asyncio.Queue]:
        """A queue woken by any of ``topics`` of the feed ``client_id`` reads, and by every nudge of
        it, for as long as the view is open."""
        queue: asyncio.Queue = asyncio.Queue(maxsize=maxsize)
        view = (client_id, queue, frozenset(topics))
        self._views.append(view)
        try:
            yield queue
        finally:
            self._views.remove(view)

    def wake(self, feed: GridFeed, topic: str | None = None) -> None:
        """Wake the views of every browser reading ``feed``: those listening for ``topic``, or all of
        them for ``None`` (a nudge: something changed that no module published, an operator action)."""
        for client_id, queue, topics in self._views:
            if (topic is None or topic in topics) and self.reads(client_id) is feed:
                offer(queue, Event(topic))

    def nudge(self, client_id: str) -> None:
        """Wake every view of one browser: the feed it reads changed (it switched source)."""
        for viewer, queue, _ in self._views:
            if viewer == client_id:
                offer(queue)


class GridFeed:
    """One stream of the grid-monitor pipeline, as the panels see it: its measurement window, its
    islands, alarm list, outage log, the modules' statuses and the feed's own.

    ``LIVE`` follows the shared run of the simulation (``key``), for everyone. A browser replaying a
    history has a feed of its own (``feeds.FEEDS``) that follows its run (``run``, under the browser's
    client id): when that run's stream starts over (a seek, a step back, a loop, a switch) the feed
    starts over too, and it ends when the run does. Only ``LIVE`` reads the grid (``grid``): there is
    one, whatever is replayed.
    """

    def __init__(self, key: str = KEY, *, run: PipelineRun | None = None, views: Views | None = None) -> None:
        self.key = key
        #: The browser's run this feed replays; ``None`` for the live grid's.
        self.run = run
        #: The source this feed shows: the history its run was on when the feed started.
        self.source = SOURCE if run is None else run.sources.source
        self._views = VIEWS if views is None else views
        self._topology: asyncio.Future | None = None
        #: Whether the grid must be read again once the read under way is done.
        self._reread = False
        self._cim = ThreadPoolExecutor(1, thread_name_prefix="grid-monitor-cim")
        #: A reader of the replayed history, built alone (``named_history``) the first time it is
        #: needed: the run's own instance is busy playing. ``False`` once it could not be built.
        self._reader = None
        #: The read of the seconds before a replay's first frame, while it runs (``_backfill``).
        self._backfilling: asyncio.Task | None = None
        #: The frames played while that read runs, kept out of the window until it is back (or
        #: ``HOLD_SECONDS`` have passed), so a view is sent the window whole and not one point first.
        self._held: list[PmuFrame] | None = None
        self.reset()

    def reset(self) -> None:
        """Forget everything heard: the state of a server that has just started."""
        #: The stream of the run shown (a replay's; ``None`` until its first message).
        self._stream: int | None = None
        self.window = MeasurementWindow(WINDOW_SECONDS)
        self.alarms = AlarmStore()
        #: The latest islanding assessment, its main system recovered; ``None`` until the first.
        self.islanding: IslandingResult | None = None
        #: Each station's island (0 is the main system), from that assessment.
        self.island_of: dict[str, int] = {}
        self.outages = LineOutageLog(events=[])
        #: The mode bank and the N4SID estimates of its horizon, folded as the oscillations panel draws them.
        self._oscillations = Oscillations()
        self.topology: Topology | None = None
        self.feed: PlayerStatus | None = None
        self.frames = 0
        self._last_frame_at: float | None = None
        #: The newest frame's own time, kept when a replay starts over (``now``).
        self._frame_time: float | None = None
        #: The time of the frame a replay was started from (``seed``), until its stream starts over.
        self._seeded: datetime | None = None
        #: One row per module, by name: a run that starts over gets new instances, which replace the old.
        self._statuses: dict[str, tuple[str, _Status]] = {}
        #: Each module's current instance (its app uuid), by name.
        self._instances: dict[str, str] = {}
        #: Each module's dashboard, by name, from the class of its results (``DASHBOARDS``): known from
        #: the pipeline file at once, so a restored alarm has one before its module is heard from.
        self._dashboards: dict[str, str] = {
            module.name: DASHBOARDS[output]
            for module in PIPELINE.modules
            for output in module.outputs
            if output in DASHBOARDS
        }
        #: The instances whose alarms were restored open, by module name: cleared when it is next heard.
        self._restored_open: dict[str, set[str]] = {}
        self._header = asyncio.Event()

    # --- following the run --------------------------------------------------

    async def follow(self) -> None:
        """Read the run until cancelled; a replay's, also until it closes."""
        link = transport()
        ends = (PipelineClosed,) if self.run is not None else ()
        with (
            link.subscribe(PmuFrame, app=PIPELINE.app, key=self.key, overflow=Overflow.DROP_OLDEST, maxsize=FRAME_BACKLOG) as frames,
            link.subscribe(
                PlayerStatus, AlarmAction, *PIPELINE.results, *ends, app=PIPELINE.app, key=self.key, overflow=Overflow.GROW
            ) as results,
        ):
            if self.run is None:
                # Subscribed first, so nothing published while the recording is read is missed; what is
                # in both is applied once (AlarmStore). A replay's alarms are not recorded.
                await self.restore()
            tasks = [asyncio.create_task(self._frames(frames)), asyncio.create_task(self._results(results))]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            for task in done:
                task.result()  # a failure is the caller's to report

    async def _frames(self, frames) -> None:
        async for key, frame in frames:
            if not self._current(key):
                continue
            if self._seeded is not None and frame.timestamp <= self._seeded:
                continue  # the frame it was seeded with, which was still on its way
            self.on_frame(frame)

    def on_frame(self, frame: PmuFrame) -> None:
        self.frames += 1
        self._last_frame_at = time.time()
        self._frame_time = frame.timestamp.timestamp()
        if self._held is not None:
            self._held.append(frame)
            return
        if self.window.header is None and self.run is not None and self._start_backfill(frame):
            self._held = [frame]
            return
        self._append(frame)

    def _append(self, frame: PmuFrame) -> None:
        generation = self.window.generation
        self.window.append(frame)
        self._header.set()
        if generation and self.window.generation != generation and self.run is None:
            self._layout_changed()

    def _current(self, key: str) -> bool:
        """Whether a message under ``key`` is of the stream this feed shows. Only a replay asks: a
        message of another run of its browser is not its, one of an older stream is late, and the
        first of a newer stream starts the feed over."""
        if self.run is None:
            return True
        parsed = StreamKey.parse(key)
        if parsed.run_id not in (0, self.run.run_id):
            return False
        if self._stream is None or parsed.stream > self._stream:
            if self._stream is not None:
                self._start_over()
            self._stream = parsed.stream
        return parsed.stream == self._stream

    def catch_up(self) -> None:
        """Start a replay's feed over when its run's stream has and then stopped with nothing to show:
        a seek to where there is no data, or one that failed. No message says so (a browser's run keeps
        its status to itself), so what was heard before it would stay on screen as if it were there. A
        stream still running is left to its first message, so a seek does not blank the panels."""
        stream = self.run.stream_key.stream
        if self._stream is None or stream <= self._stream:
            return
        status = self.run.status()
        if status.error or status.ended:
            self._start_over()
            self._stream = stream

    def _start_over(self) -> None:
        """The replay's stream started over: what was heard is not about what comes next. Its open
        alarms are closed, at the last instant played, and kept; the rest starts again, and every
        view of the feed is sent it."""
        t = self.now()
        for uuid in {alarm.app_uuid for alarm in self.alarms.list() if alarm.t_end is None}:
            self.alarms.retire(uuid, t, "Alarm cleared: the replay moved.")
        if self._backfilling is not None:
            self._backfilling.cancel()  # of where the replay was: the window it would fill is gone
            self._backfilling = None
        self._held = None
        self.window.clear()
        self._header.clear()
        self._seeded = None
        self._statuses.clear()  # each module says its own again, once it has assessed what comes next
        self.islanding, self.island_of = None, {}
        self.outages = LineOutageLog(events=[])
        self._oscillations = Oscillations()
        self.nudge()

    def seed(self, frame: PmuFrame | None, stream: int) -> None:
        """Start a replay's feed from its run as it is now: its stream, and the frame at its cursor,
        which a paused run published before the feed subscribed."""
        self._stream = stream
        if frame is not None:
            self._seeded = frame.timestamp
            self.on_frame(frame)

    def _start_backfill(self, frame: PmuFrame) -> bool:
        """A replay's stream has its first frame (a seek, a step back, a loop, a replay opened):
        read the ``WINDOW_SECONDS`` before it from the history, so the window is full at once, as a
        past time's is, rather than growing from one point. Only the window: the modules start at
        the frame played, as they would have had the replay started there.

        Returns whether it reads, in which case the frames played are held until it is back.
        """
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False  # a test feeding frames by hand, with no loop: nothing to read on
        reader = self._history_reader()
        if reader is None:
            return False
        self._backfilling = loop.create_task(self._backfill(reader, frame.timestamp))
        return True

    async def _backfill(self, reader, first: datetime) -> None:
        start = first - timedelta(seconds=WINDOW_SECONDS)
        reading = asyncio.ensure_future(
            asyncio.to_thread(lambda: [each for each in reader.read(start, first) if isinstance(each, PmuFrame)])
        )
        try:
            try:
                before = await asyncio.wait_for(asyncio.shield(reading), HOLD_SECONDS)
            except TimeoutError:
                # Slow: show what is played, and put the seconds before it in when they come.
                self._release([])
                generation = self.window.generation
                before = await reading
                if self.window.generation == generation:  # else the replay moved, or its layout changed
                    self.window.backfill(before)  # a view sees the new generation at its next tick
                return
        except asyncio.CancelledError:
            reading.cancel()
            raise
        except Exception:  # the window then fills as the replay plays, as it did
            logger.exception("could not read the %d s before a replay of %s", WINDOW_SECONDS, self.source)
            before = []
        self._release(before)

    def _release(self, before: list[PmuFrame]) -> None:
        """Into the window: the frames read from before the replay's first, then those it held."""
        held, self._held = self._held or [], None
        if not held:
            return
        layout, first = held[0].header.header_id, held[0].timestamp
        for frame in before:
            if frame.header.header_id == layout and frame.timestamp < first:
                self._append(frame)
        for frame in held:
            self._append(frame)

    def _history_reader(self):
        """The replayed history, as a reader of its own; ``None`` when it cannot be had."""
        if self._reader is None:
            try:
                self._reader = named_history(self.source) or False
            except Exception:
                logger.exception("could not build a reader of %s", self.source)
                self._reader = False
        return self._reader or None

    def now(self) -> float:
        """What time it is on this feed, epoch seconds: the wall clock's on the live grid; on a replay,
        the instant last played, which is when what an operator does to its alarms happens."""
        return time.time() if self.run is None or self._frame_time is None else self._frame_time

    def _layout_changed(self) -> None:
        """The simulation rebuilt its model: the grid may not be the one read, so read it again."""
        if self._topology is None:
            return  # nobody has asked for it yet: the first read will be of the grid as it is now
        if not self._topology.done():
            self._reread = True  # it may have read the grid before the change
            return
        self._topology = None
        self._read()

    async def _results(self, results) -> None:
        async for key, message in results:
            if isinstance(message, PipelineClosed):
                if self.run is not None and StreamKey.parse(key).run_id in (0, self.run.run_id):
                    return  # the replay's run stopped: nothing more will come
                continue
            if not self._current(key):
                continue
            try:
                self.handle(message)
            except Exception:  # one bad message must not end the follower
                logger.exception("could not handle %s", type(message).__name__)

    def handle(self, message) -> None:
        if isinstance(message, (IslandingDetectionResult, AlarmMessage, LineOutageResult, ModeEstimationResult, ModeBankResult)):
            self._instance(message.app.name, message.app.uuid, message.timestamp.timestamp())
        if type(message) in DASHBOARDS:
            self._dashboards[message.app.name] = DASHBOARDS[type(message)]
        if isinstance(message, PlayerStatus):
            self.feed = message
        elif isinstance(message, IslandingDetectionResult):
            self._status(message, message.result.status)
            assessment = fold_islanding(self.window.header, message)
            if assessment is not None:  # else it was made on another layout: keep the last one
                self.islanding, self.island_of = assessment, island_of(assessment)
                self._wake(ISLANDING)
        elif isinstance(message, AlarmMessage):
            if self.run is not None and message.type == "not_critical" and message.alarm_uuid not in self.alarms:
                return  # raised while this browser's run was on another history: not this replay's
            self.alarms.event(message)
            self._wake(ALARMS)
        elif isinstance(message, AlarmAction):
            if self.alarms.act(message):
                self._wake(ALARMS)
        elif isinstance(message, LineOutageResult):
            self._status(message, message.result.status)
            self.outages, changed = fold_outages(self.outages, message, self.branch_of)
            if changed:
                self._wake(LINE_OUTAGE)
        elif isinstance(message, ModeEstimationResult):
            self._status(message, message.result.status)
            self._oscillations = fold_estimate(self._oscillations, message)
            self._wake(OSCILLATIONS)
        elif isinstance(message, ModeBankResult):
            self._status(message, message.result.status)  # its alarms reach ALARMS as AlarmEvents
            self._oscillations = fold_bank(self._oscillations, message)
            self._wake(OSCILLATIONS)
        elif isinstance(message, ResultEnvelope) and getattr(message.result, "status", None) in MODULE_STATUSES:
            # Any other module of the pipeline: one whose result says its status (pswamp_models.common's
            # AppStatus) shows in the Status panel, with no edit here. One that says none stays off it,
            # rather than be shown as OK without having said so.
            self._status(message, message.result.status)

    def _instance(self, name: str, uuid: str, t: float) -> None:
        """A module heard from a new instance (its run started over): the old one will never clear
        the alarms it left open, so they are cleared here, or they would stay active for everyone."""
        old = self._instances.get(name)
        self._instances[name] = uuid
        if old is not None and old != uuid and self.alarms.retire(old, t, "Alarm cleared: the module was restarted."):
            self._wake(ALARMS)
        gone = self._restored_open.pop(name, set()) - {uuid}
        if any([self.alarms.retire(each, t, "Alarm cleared: the server was restarted.") for each in gone]):
            self._wake(ALARMS)

    # --- the recorded alarms ------------------------------------------------

    def _records(self):
        """The pipeline's recorder of alarms, as a reader; ``None`` when the pipeline has none."""
        return history_source(RECORDS)

    async def restore(self) -> int:
        """Replay the alarms and actions ``RECORDS`` kept over the last ``RESTORE_HOURS`` into the list
        (read off the loop). Returns how many messages were applied; 0 when nothing is recorded."""
        records = self._records()
        if records is None:
            return 0
        since = datetime.now(UTC) - timedelta(hours=RESTORE_HOURS)
        try:
            messages = await asyncio.to_thread(lambda: list(records.read_messages(since, topics=ALARM_TOPICS)))
        except Exception:  # an unreadable recording must not keep the monitor from following the grid
            logger.exception("could not restore the alarm list from %s", RECORDS)
            return 0
        for message in messages:
            if isinstance(message, AlarmMessage):
                self.alarms.event(message)
            else:
                self.alarms.act(message)
        for name, uuid in self.alarms.open_alarms():
            self._restored_open.setdefault(name, set()).add(uuid)
        if messages:
            logger.info("restored %d alarm events and actions from %s", len(messages), RECORDS)
            self._wake(ALARMS)
        return len(messages)

    async def alarm_history(self, start: datetime, end: datetime, limit: int) -> list[Alarm] | None:
        """The alarms ``RECORDS`` holds an event of between ``start`` and ``end``, newest first, each
        with its module's dashboard; ``None`` when the pipeline records none."""
        records = self._records()
        if records is None:
            return None

        def fold() -> AlarmStore:
            store = AlarmStore(limit=limit)
            for message in records.read_messages(start, end, topics=ALARM_TOPICS):
                if isinstance(message, AlarmMessage):
                    store.event(message)
                else:
                    store.act(message)
            return store

        store = await asyncio.to_thread(fold)
        return [alarm.model_copy(update={"dashboard": self._dashboards.get(alarm.app_name)}) for alarm in store.list()]

    async def act(self, alarm_uuid: str, type: AlarmActionType, message: str, client_id: str) -> bool:
        """Publish an operator's action on a live alarm, for everyone; False, and nothing published, for
        an alarm not in the list. The list changes when the action is heard back (``handle``). Only
        ``LIVE`` publishes: a replay's alarms are its browser's, and changed in place (``annotate``)."""
        if alarm_uuid not in self.alarms:
            return False
        action = AlarmAction(
            timestamp=datetime.now(UTC), alarm_uuid=alarm_uuid, type=type, message=message, client_id=client_id
        )
        await transport().publish(action, app=PIPELINE.app, key=KEY)
        return True

    def _status(self, result, status: str) -> None:
        self._statuses[result.app.name] = (result.app.uuid, _Status(result.app.name, status, result.timestamp.timestamp(), time.time()))

    @property
    def oscillations(self) -> OscillationState:
        """The mode bank and the N4SID estimates of its horizon, as the oscillations panel draws them."""
        return self._oscillations.state

    def branch_of(self, current: MeasuredCurrent) -> str:
        """The branch a current measures, by its ``GridBranch.name``: through its CIM Analog, or, before
        the topology is read (or for a stream with no Analogs), the branch its channel names."""
        topology = self.topology if self.topology is not None else LIVE.topology  # a replay reads none
        if topology is not None and current.analog in topology.branch_of_analog:
            return topology.branch_of_analog[current.analog]
        return current.channel.removeprefix("I_")

    # --- what the panels read -----------------------------------------------

    async def wait_header(self, timeout: float) -> bool:
        """Whether a frame has arrived, waiting up to ``timeout`` seconds for the first."""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._header.wait(), timeout)
        return self._header.is_set()

    def _read(self) -> asyncio.Future:
        """The read of the grid under way or done, starting one when there is none (or it failed)."""
        if self._topology is None or (self._topology.done() and self._topology.exception() is not None):
            loop = asyncio.get_running_loop()
            self._reread = False
            self._topology = asyncio.ensure_future(loop.run_in_executor(self._cim, read_topology))
            self._topology.add_done_callback(self._read_done)
        return self._topology

    def _read_done(self, future: asyncio.Future) -> None:
        if future is not self._topology or future.cancelled():
            return
        if future.exception() is not None:
            logger.warning("could not read the grid: %s", future.exception())
            return
        self.topology = future.result()
        if self._reread:  # the layout changed while it was read
            self._topology = None
            self._read()

    async def grid(self) -> Topology:
        """The grid, read from the CIM graph (off the loop), however many ask at once; read again
        when the simulation rebuilds its model."""
        return await asyncio.shield(self._read())

    def _stale(self, entry: _Status) -> bool:
        """Whether a module has gone unheard for too long. On a replay, also by its own time: the
        modules of a paused one have nothing to say, and what they said last still holds."""
        unheard = time.time() - entry.received_at > STALE_AFTER
        return unheard and (self.run is None or self.now() - entry.t > STALE_AFTER)

    def statuses(self) -> list[AppStatus]:
        return [
            AppStatus(
                uuid=uuid,
                app_name=entry.app_name,
                status=entry.status,
                t=entry.t,
                received_at=entry.received_at,
                stale=self._stale(entry),
                dashboard=self._dashboards.get(entry.app_name),
            )
            for _, (uuid, entry) in sorted(self._statuses.items())
        ]

    def alarm_list(self) -> list[Alarm]:
        """The alarm list, newest first, each alarm with its module's dashboard. That is looked up
        now, not when the alarm arrived: a module may raise an alarm before its first result says
        which dashboard shows it (the mode bank publishes a frame's alarms before its body)."""
        return [
            alarm.model_copy(update={"dashboard": self._dashboards.get(alarm.app_name)}) for alarm in self.alarms.list()
        ]

    def feed_status(self) -> FeedStatus:
        header = self.window.header
        replay = self.run is not None
        return FeedStatus(
            source=self.source,
            mode="replay" if replay else "live",
            streaming=self._last_frame_at is not None and time.time() - self._last_frame_at < STREAMING_WITHIN,
            data_rate=header.data_rate if header else 0.0,
            n_channels=header.n_columns if header else 0,
            frames=self.frames,
            error=self.run.status().error if replay else (self.feed.error if self.feed else None),
        )

    # --- waking views -------------------------------------------------------

    def _wake(self, topic: str) -> None:
        self._views.wake(self, topic)

    def nudge(self) -> None:
        """Wake every view of this feed: something changed that no module published (an operator action)."""
        self._views.wake(self)


#: Every open event-driven view, by browser (see ``Views``).
VIEWS = Views()
#: The live grid's feed: the shared run of the simulation, for every browser not replaying.
LIVE = GridFeed()


async def accept(ws: WebSocket) -> bool:
    """Accept a panel's socket; refuse it (1008) without a usable client id. Every client sees the
    same grid, but a socket still says whose it is, as every socket in this backend does."""
    if read_client_id(ws) is None:
        await refuse_socket(ws)
        return False
    await ws.accept()
    return True


@contextlib.asynccontextmanager
async def lifespan(app):
    """Follow the shared run for as long as the server is up, and read the grid in the background."""
    LIVE.reset()
    follower = asyncio.create_task(LIVE.follow(), name="grid-monitor.follow")
    topology = asyncio.create_task(LIVE.grid(), name="grid-monitor.topology")

    def report(task: asyncio.Task) -> None:
        if not task.cancelled() and task.exception() is not None:
            logger.error("%s failed", task.get_name(), exc_info=task.exception())

    follower.add_done_callback(report)
    topology.add_done_callback(report)
    try:
        yield
    finally:
        for task in (follower, topology):
            task.cancel()
        await asyncio.gather(follower, topology, return_exceptions=True)
