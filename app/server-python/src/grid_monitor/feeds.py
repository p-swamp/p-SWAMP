"""The grid-monitor pipeline's runs, one per browser, and the feed each browser's panels read.

What:

- ``REGISTRY``: every browser's run of the grid-monitor pipeline (``live.PIPELINE``), at most
  ``GRID_MONITOR_MAX_RUNS``. The monitor's player socket (``grid_monitor.player``) holds it. A run
  starts on the pipeline's first source, the simulation, and follows its shared run; the browser can
  switch it to a history (``GRID_MONITOR_SOURCES``) and replay that in its own run.
- ``FEEDS``: the feed each browser reads. ``LIVE`` unless its run is on a history: then a
  ``GridFeed`` of its own that follows that run, started when first asked for and dropped once the
  run leaves that history (or ends). Starting or dropping one wakes that browser's views.
- ``feed_for(client_id)``: what every panel builds its message from, on each tick or wake, so a
  switch reaches every panel without any of them holding a feed.

Why: a replay is one browser's (its own run, modules, window and alarm list), while everyone else
stays on the live grid, which is everyone's. One registry, because the islanding detection app's page
holds the same browser's run, and its errors must reach that browser's tray once. That app serves the
pipeline (``serve_pipeline(PIPELINE, REGISTRY)``): its lifespan starts the simulation, and stops
these runs on the way out.
"""

from __future__ import annotations

import asyncio
import contextlib
import time

from shared import get_logger, run_registry

from pswamp_core.pipeline import PipelineRegistry, PipelineRun
from pswamp_models.pmu import PmuFrame

from .live import LIVE, PIPELINE, VIEWS, GridFeed, Views
from .live import lifespan as live_lifespan

__all__ = ["FEEDS", "REGISTRY", "Feeds", "feed_for", "lifespan"]

logger = get_logger("grid-monitor")

#: A replay's follower that fails follows again after this many seconds, doubling to the maximum while
#: it keeps failing; one that ran for the maximum before it failed starts the wait over.
RESTART_S, MAX_RESTART_S = 1.0, 30.0

REGISTRY = run_registry(PIPELINE)


class Feeds:
    """The feed each browser reads (see the module). Everything here runs on the event loop."""

    def __init__(self, registry: PipelineRegistry[PipelineRun], live: GridFeed, views: Views) -> None:
        self._registry = registry
        self._live = live
        self._views = views
        #: Each replaying browser's feed, and the task following its run.
        self._replays: dict[str, tuple[GridFeed, asyncio.Task]] = {}

    def of(self, client_id: str | None) -> GridFeed:
        """The feed ``client_id`` reads now. Starts its replay's feed when its run has just switched to
        a history, and drops it when the run has left it, for the live grid or another history: what
        one history said is never shown as another's, not even while that one opens, or fails to."""
        if not client_id:
            return self._live
        run = self._registry.peek(client_id)
        entry = self._replays.get(client_id)
        if run is None or run.sources.live:
            if entry is not None:
                self._drop(client_id)
                logger.info("client %s is back on the live grid", client_id)
            return self._live
        if entry is not None:
            feed = entry[0]
            if feed.run is run and feed.source == run.sources.source:
                feed.catch_up()
                return feed
            self._drop(client_id)  # another history, or a new run of this browser (the old one was evicted)
        return self._start(client_id, run)

    def peek(self, client_id: str) -> GridFeed:
        """The feed ``client_id`` reads, starting and dropping nothing: what waking a view asks. A
        replay not yet started is read as live until ``of`` starts it, which wakes the views."""
        entry = self._replays.get(client_id)
        if entry is None:
            return self._live
        run = self._registry.peek(client_id)
        return entry[0] if run is entry[0].run and not run.sources.live else self._live

    def _start(self, client_id: str, run: PipelineRun) -> GridFeed:
        feed = GridFeed(run.key, run=run, views=self._views)
        # The frame at the history's cursor, which the run published before this feed subscribed;
        # not one it was following from the live grid before the switch.
        frame = run.frame if isinstance(run.frame, PmuFrame) and run.frame is run.router.last_frame else None
        feed.seed(frame, run.stream_key.stream)
        task = asyncio.create_task(self._follow(client_id, feed), name=f"grid-monitor.replay.{client_id}")
        task.add_done_callback(lambda _done: self._ended(client_id, feed))
        self._replays[client_id] = (feed, task)
        logger.info("client %s replays %s", client_id, run.sources.source)
        self._views.nudge(client_id)
        return feed

    def _drop(self, client_id: str) -> None:
        _, task = self._replays.pop(client_id)
        task.cancel()
        self._views.nudge(client_id)

    async def _follow(self, client_id: str, feed: GridFeed) -> None:
        """Follow ``feed``'s run until it closes. A follower that fails is started again after a wait,
        and the feed keeps what it has: dropped, it would be started anew by the next view to ask, and
        fail again at once."""
        delay = RESTART_S
        while True:
            started = time.monotonic()
            try:
                await feed.follow()
                return
            except Exception:
                logger.exception("the replay feed of client %s failed", client_id)
            if time.monotonic() - started >= MAX_RESTART_S:
                delay = RESTART_S
            await asyncio.sleep(delay)
            delay = min(delay * 2, MAX_RESTART_S)

    def _ended(self, client_id: str, feed: GridFeed) -> None:
        """A replay's feed stopped following: its run closed."""
        entry = self._replays.get(client_id)
        if entry is not None and entry[0] is feed:
            del self._replays[client_id]
            self._views.nudge(client_id)

    async def close(self) -> None:
        """Stop following every replay: the server is stopping."""
        tasks = [task for _, task in self._replays.values()]
        self._replays.clear()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


FEEDS = Feeds(REGISTRY, LIVE, VIEWS)
VIEWS.reads = FEEDS.peek
#: The feed a browser's panels read now (``Feeds.of``).
feed_for = FEEDS.of


@contextlib.asynccontextmanager
async def lifespan(app):
    """The live grid's follower for as long as the server is up (``live.lifespan``), and every
    replay's feed stopped on the way out."""
    async with live_lifespan(app):
        try:
            yield
        finally:
            await FEEDS.close()
