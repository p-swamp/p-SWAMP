"""A stream read by worker processes: the same frames as in this process, with the pool's behaviour.

A worker has a connection of its own, so these run the stub on a real socket."""

from __future__ import annotations

import contextlib
import threading
import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest
import uvicorn
from remote_data_stub import STATIONS, create_app

from pswamp_core.sources import SourceModule
from pswamp_core.time_range import TimeRange
from pswamp_models.pmu import PmuFrame, PmuHeader
from pswamp_modules.remote_history import RemoteHistory
from pswamp_modules.remote_history.worker import STEP, WINDOW, close_pool, shared_pool

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
STEP_MS = 20
#: More than the credit window, so that every read of the whole range has to be given credit back.
COUNT = 2 * WINDOW + STEP + 7
HEADER = PmuHeader(station=["A"], channel=["f"], measurement=["f"], units=["Hz"], data_rate=50.0)


class Many(SourceModule):
    name = "many-frames"
    kind = "history"
    fail_at: int | None = None

    def coverage(self) -> TimeRange:
        return TimeRange(T0, T0 + timedelta(milliseconds=STEP_MS * COUNT))

    def read(self, start=None, end=None):
        for index in range(COUNT):
            if index == self.fail_at:
                raise ValueError("the store broke")
            frame = PmuFrame(timestamp=T0 + timedelta(milliseconds=STEP_MS * index), mRID="x", header=HEADER, values=[50.0])
            if TimeRange(start, end).contains(frame.timestamp):
                yield frame


class Failing(Many):
    name = "failing-frames"
    fail_at = 30


@contextlib.contextmanager
def serve(source: SourceModule):
    """The stub over ``source`` on a free port of this machine: its base url."""
    server = uvicorn.Server(uvicorn.Config(create_app(source, stations=STATIONS[:5]), host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started:
        assert time.monotonic() < deadline, "the stub did not start"
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(10)


@pytest.fixture(autouse=True)
def _end_the_workers():
    yield
    close_pool()


async def in_this_process(url: str, **settings) -> list[PmuFrame]:
    async with httpx.AsyncClient(base_url=url) as http:
        remote = RemoteHistory("remote", url=url, http_client=http, **settings)
        return [frame async for frame in remote.aread()]


@pytest.mark.parametrize("wire_format", ["msgpack", "json"])
async def test_a_worker_reads_the_frames_this_process_would_read(wire_format):
    with serve(Many("served")) as url:
        expected = await in_this_process(url, page=100, format=wire_format)
        got = [frame async for frame in RemoteHistory("remote", url=url, page=100, workers=1, format=wire_format).aread()]

    assert len(got) == COUNT
    assert got == expected  # in order and whole, through more frames than the credit window


async def test_closing_a_stream_early_frees_its_worker_for_the_next_read():
    with serve(Many("served")) as url:
        remote = RemoteHistory("remote", url=url, workers=1)
        stream = remote.aread()
        first = await anext(stream)
        await stream.aclose()  # a seek
        (worker,) = shared_pool(1).workers
        assert worker.load == 0

        resumed = [frame async for frame in remote.aread(first.timestamp + timedelta(milliseconds=STEP_MS))]

    assert len(resumed) == COUNT - 1 and shared_pool(1).workers == [worker]  # the same process


async def test_streams_are_spread_over_the_workers_up_to_the_most_asked_for():
    with serve(Many("served")) as url:
        streams = [RemoteHistory(f"remote{n}", url=url, workers=2).aread() for n in range(3)]
        try:
            for stream in streams:
                await anext(stream)
            loads = sorted(worker.load for worker in shared_pool(2).workers)
        finally:
            for stream in streams:
                await stream.aclose()

    assert loads == [1, 2]  # two processes, the third stream sharing one


async def test_what_goes_wrong_in_the_worker_fails_the_stream_here():
    with serve(Failing("served")) as url:
        with pytest.raises(RuntimeError, match="failed at the service.*the store broke"):
            async for _ in RemoteHistory("remote", url=url, workers=1).aread():
                pass


async def test_a_worker_that_is_gone_fails_its_streams_and_the_next_read_starts_another():
    with serve(Many("served")) as url:
        remote = RemoteHistory("remote", url=url, workers=1)
        stream = remote.aread()
        await anext(stream)
        (worker,) = shared_pool(1).workers
        worker._process.terminate()
        with pytest.raises(RuntimeError, match="ended"):
            async for _ in stream:
                pass

        assert len([frame async for frame in remote.aread()]) == COUNT
    assert shared_pool(1).workers != [worker]


def test_workers_read_through_a_connection_of_their_own():
    with pytest.raises(ValueError, match="http_client"):
        RemoteHistory("remote", url="http://stub", workers=1, http_client=httpx.AsyncClient())
