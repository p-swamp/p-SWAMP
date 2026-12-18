# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""Worker processes that read a ``RemoteHistory`` stream, so that several streams use several cores.

One stream is a few milliseconds of Python per frame to decode and map to PMU columns (a hundred stations at
50 Hz is a third of a core), and a process has one core's worth of interpreter, whatever its
threads. A worker is a process of its own (as the live simulation's engine is) that runs the
read, ``RemoteHistory._acolumns``, and sends up what it makes of each timestamp: its time, the
header rows of its columns and their values, a small message. The server only builds each ``PmuFrame`` of it.

- A pool of at most ``WORKERS`` processes is shared by every stream of the server, each
  started when a stream finds all the others busy, and given the stream of fewest. A worker
  runs several streams at once on its own event loop, so ``WORKERS`` below the number of
  streams shares a core between them, as one process does without workers.
- **Flow control is by credit**: a worker may have sent ``WINDOW`` frames ahead of what the
  reader has taken, which the reader gives back ``STEP`` at a time. Without it a worker would
  read a month in a minute and fill the server's memory, where a paused replay used to leave
  the connection unread and the service waiting.
- Closing a stream early (a seek) tells its worker, which closes the connection to the
  service. A worker that is gone fails its streams, and the next stream starts another.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import multiprocessing
import threading
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

__all__ = ["WorkerPool", "close_pool", "shared_pool"]

#: Frames a worker may have sent ahead of the reader (a few seconds of a 50 Hz stream).
WINDOW = 256
#: Frames the reader takes between giving credit back; a divisor of ``WINDOW``.
STEP = 64

_jobs = itertools.count(1)


# -- the worker's side ---------------------------------------------------------------------------


def _serve(down, up) -> None:
    """The worker's process: ``down`` is what the server tells it, ``up`` what it says back."""
    try:
        asyncio.run(_main(down, up))
    except (KeyboardInterrupt, EOFError, BrokenPipeError, OSError):
        pass


async def _main(down, up) -> None:
    from .source import RemoteHistory  # the process's own import, after it was started

    loop = asyncio.get_running_loop()
    commands: asyncio.Queue = asyncio.Queue()

    def listen() -> None:
        try:
            while True:
                loop.call_soon_threadsafe(commands.put_nowait, down.recv())
        except (EOFError, OSError):
            loop.call_soon_threadsafe(commands.put_nowait, None)  # the server is gone

    threading.Thread(target=listen, name="remote-history-listen", daemon=True).start()

    tasks: dict[int, asyncio.Task] = {}
    credits: dict[int, asyncio.Semaphore] = {}
    try:
        while (command := await commands.get()) is not None:
            match command:
                case ("start", job, spec, start, end, stations):
                    source = RemoteHistory(
                        spec["source"], url=spec["url"], timeout=spec["timeout"],
                        coverage_timeout=spec["coverage_timeout"], page=spec["page"], format=spec["format"],
                    )
                    credits[job] = asyncio.Semaphore(WINDOW)
                    tasks[job] = asyncio.create_task(_read(job, source, start, end, stations, credits[job], up))
                    tasks[job].add_done_callback(lambda _, job=job: (tasks.pop(job, None), credits.pop(job, None)))
                case ("credit", job, count):
                    if job in credits:
                        for _ in range(count):
                            credits[job].release()
                case ("cancel", job):
                    if job in tasks:
                        tasks[job].cancel()
    finally:
        for task in list(tasks.values()):
            task.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)


async def _read(job: int, source: Any, start, end, stations, credit: asyncio.Semaphore, up) -> None:
    """One stream: each timestamp's columns up, as far as the credit allows, then ``end`` or ``error``."""
    try:
        try:
            async with contextlib.aclosing(source._acolumns(start, end, stations)) as columns:
                async for item in columns:
                    await credit.acquire()
                    up.send(("frame", job, item))
            up.send(("end", job))
        except asyncio.CancelledError:
            raise
        except Exception as error:
            text = str(error) if isinstance(error, (ConnectionError, RuntimeError)) else f"{type(error).__name__}: {error}"
            up.send(("error", job, isinstance(error, ConnectionError), text))
    except (BrokenPipeError, OSError):
        pass  # the server is gone, and so is any use in reading


# -- the server's side ---------------------------------------------------------------------------


class _Worker:
    """One worker process, and the streams it is reading, each of which has a queue on its own loop."""

    def __init__(self) -> None:
        context = multiprocessing.get_context("spawn")  # nothing of the server's state comes along
        down_read, self._down = context.Pipe(duplex=False)
        self._up, up_write = context.Pipe(duplex=False)
        self._process = context.Process(target=_serve, args=(down_read, up_write), name="remote-history-worker", daemon=True)
        self._process.start()
        down_read.close()
        up_write.close()
        self.alive = True
        self.routes: dict[int, tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = {}
        self._sending = threading.Lock()  # streams on several loops (scripts) share the pipe
        threading.Thread(target=self._receive, name="remote-history-receive", daemon=True).start()

    @property
    def load(self) -> int:
        return len(self.routes)

    def _receive(self) -> None:
        try:
            while True:
                message = self._up.recv()
                self._deliver(message[1], message)
        except (EOFError, OSError):
            pass
        self.alive = False
        for job in list(self.routes):
            self._deliver(job, ("dead", job))

    def _deliver(self, job: int, message: tuple) -> None:
        route = self.routes.get(job)
        if route is not None:
            loop, queue = route
            with contextlib.suppress(RuntimeError):  # that loop has closed: nobody is reading
                loop.call_soon_threadsafe(queue.put_nowait, message)

    def send(self, message: tuple | None) -> None:
        with self._sending:
            self._down.send(message)

    def _send_to_job(self, message: tuple) -> None:
        """``send``, for a stream that is reading: a pipe already broken says the worker is gone, as the
        ``dead`` its receiving thread delivers later would, and can arrive before it."""
        try:
            self.send(message)
        except (BrokenPipeError, OSError) as error:
            self.alive = False
            raise RuntimeError("the remote-history worker process ended") from error

    async def columns(
        self,
        job: int,
        queue: asyncio.Queue,
        spec: dict,
        start: datetime | None,
        end: datetime | None,
        stations: list[str] | None,
    ) -> AsyncIterator[tuple]:
        finished = False
        try:
            self._send_to_job(("start", job, spec, start, end, stations))
            taken = 0
            while True:
                message = await queue.get()
                match message:
                    case ("frame", _, item):
                        yield item
                        taken += 1
                        if taken % STEP == 0:
                            self._send_to_job(("credit", job, STEP))
                    case ("end", _):
                        finished = True
                        return
                    case ("error", _, is_connection, text):
                        finished = True
                        raise (ConnectionError if is_connection else RuntimeError)(text)
                    case _:
                        finished = True
                        raise RuntimeError("the remote-history worker process ended")
        finally:
            self.routes.pop(job, None)
            if not finished:
                with contextlib.suppress(BrokenPipeError, OSError):
                    self.send(("cancel", job))

    def close(self, timeout: float = 5.0) -> None:
        with contextlib.suppress(BrokenPipeError, OSError):
            self.send(None)
        self._process.join(timeout=timeout)
        if self._process.is_alive():
            self._process.terminate()
        self.alive = False


class WorkerPool:
    """At most ``size`` workers, started as streams need them."""

    def __init__(self, size: int) -> None:
        self.size = size
        self.workers: list[_Worker] = []
        self._lock = threading.Lock()

    def _attach(self, job: int, queue: asyncio.Queue) -> _Worker:
        with self._lock:
            self.workers = [worker for worker in self.workers if worker.alive]
            worker = min(self.workers, key=lambda candidate: candidate.load, default=None)
            if worker is None or (worker.load > 0 and len(self.workers) < self.size):
                worker = _Worker()  # starting it takes a moment, once for each of the ``size``
                self.workers.append(worker)
            worker.routes[job] = (asyncio.get_running_loop(), queue)
            return worker

    async def columns(
        self,
        spec: dict,
        start: datetime | None,
        end: datetime | None,
        stations: list[str] | None,
    ) -> AsyncIterator[tuple]:
        """The columns of one stream, read by the least busy worker."""
        job, queue = next(_jobs), asyncio.Queue()
        worker = self._attach(job, queue)
        async with contextlib.aclosing(worker.columns(job, queue, spec, start, end, stations)) as stream:
            async for item in stream:
                yield item

    def close(self) -> None:
        with self._lock:
            workers, self.workers = self.workers, []
        for worker in workers:
            worker.close()


_pool: WorkerPool | None = None
_pool_lock = threading.Lock()


def shared_pool(size: int) -> WorkerPool:
    """The server's pool, which grows to the largest ``size`` any stream asked for."""
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = WorkerPool(size)
        else:
            _pool.size = max(_pool.size, size)
        return _pool


def close_pool() -> None:
    """End every worker (a test's end; a server's daemon workers end with it)."""
    global _pool
    with _pool_lock:
        pool, _pool = _pool, None
    if pool is not None:
        pool.close()
