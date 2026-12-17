"""Helpers shared by the app packages under src/.

Not an app package: it exposes no `router` and is never listed in `APPS` — it is
just the home for pieces every app would otherwise copy. Keep it strictly
domain-free; anything that knows about timelines, PMU records, or any one app's
state belongs in that app's own package.

Most of what an app package needs is *defined* one level down, in `pswamp_web/`,
and re-exported here. That looks backwards and is not:

`pswamp_web/` is kept self-contained — nothing inside it may import from the
rest of this backend — because the repo's two Python projects are meant to become
one, and the direction depends on how long the Qt desktop path lives: either that
package moves in under `pswamp/`, or — once Qt is gone — the root package moves in
here (§7 of `doc/WIP-context-port-from-qt-to-web-frontend.md`). Self-containment
is what keeps either move cheap. The rule is one-way, though — it says nothing
about importing *inward*, which is what this module does, and which stays legal
whichever way the consolidation goes.

Getting that direction right is what removed four "change one, change the other"
duplicates: `ClientId`, `CommandAck`, the client-id parser, and the stdout
logger were each declared twice, and ~90 lines in `api_contract.py` existed to
reunify two of them in the published contract. One definition each now.

So an app package imports from here and needs to know nothing about the layout:

    from shared import ClientId, CommandAck, SocketRegistry, get_logger

What is genuinely defined here is `SocketRegistry` — the scaffold apps' socket
bookkeeping, which `pswamp_web/` has no use for because its pages push from their
own per-connection task rather than fanning out to a client's sockets — and the
web API side of the server data architecture (doc/server-data-architecture.md),
which every app over a core pipeline uses:

    transport()           the process's transport, from PSWAMP_TRANSPORT
    app_pipeline(app)     an app's pipeline, from pipelines/<app>.toml
    run_registry(...)     an app's runs, one per client, at most <APP>_MAX_RUNS (8), each
                          reporting what it cannot put on the transport straight to the tray
    serve_pipeline(...)   an app's lifespan: its shared live runs, its errors
                          forwarded to the tray, its modules hosted here when the
                          transport is in-memory, and every run stopped on the way out
    connected_pipeline    a socket's handshake: its client's run, or a close code
    push_changes          one state message on connect and one per change
    dispatch_command      a POST's command into its client's run: 404, 409 or an ack
    dispatch_live         a POST's command to an app's live source (``LIVE_RUNS``): 503, 409 or an ack
    playback_router(...)  the player's six POSTs (play, pause, step, seek, speed, source) over
                          an app's runs, for every app with a player
"""

import asyncio
import contextlib
import logging
import os
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from pathlib import Path

from errors import HUB
from fastapi import APIRouter, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, model_validator

from pswamp_core.command_routing import CommandRefused, NoReceiver
from pswamp_core.host import serve_hosts
from pswamp_core.pipeline import CapacityError, Pipeline, PipelineRegistry, PipelineRun, start_live_runs
from pswamp_core.settings import env_key
from pswamp_core.subscription import Overflow
from pswamp_core.transport import Transport, transport_from_env
from pswamp_core.util.tasks import cancel_and_wait
from pswamp_models.common import Command, ErrorEvent
from pswamp_models.player import (
    PauseCommand,
    PlayCommand,
    SeekCommand,
    SpeedCommand,
    StepCommand,
    SwitchSourceCommand,
)

from pswamp_web.log import get_logger
from pswamp_web.pump import wait_for_disconnect
from pswamp_web.sessions import SessionRegistry
from pswamp_web.wire import (
    CLIENT_ID_PATTERN,
    ClientId,
    CommandAck,
    read_client_id,
    refuse_socket,
    send_state,
)

__all__ = [
    "CLIENT_ID_PATTERN",
    "COMMAND_RESPONSES",
    "ClientId",
    "CommandAck",
    "PIPELINES_DIR_VARIABLE",
    "SocketRegistry",
    "app_pipeline",
    "connected_pipeline",
    "dispatch_command",
    "get_logger",
    "playback_router",
    "push_changes",
    "read_client_id",
    "refuse_socket",
    "send_state",
    "serve_pipeline",
    "transport",
    "wait_for_disconnect",
]

logger = get_logger("shared")


class SocketRegistry(SessionRegistry[WebSocket]):
    """This app's live sockets, per client id.

    A `SessionRegistry` (see `pswamp_web/sessions.py`) whose session *is* the
    socket, which is what a scaffold app's command needs to reach: it changes
    per-client state and the result has to go down whatever sockets that client
    has open. The page packages register something else in the same structure --
    a channel selection, a wake-up queue -- because their pushing is done by a
    task that already holds the socket.

    Pure transport: it knows nothing about what is being sent, so every app keeps
    its own instance beside its own state.

    One client may briefly hold several sockets -- two tabs, or a reconnect
    overlapping the socket it replaces -- so a message goes to all of them, and
    registration is scoped to the connection rather than to the client. The app's
    own per-client state deliberately outlives that: a client that comes back
    resumes where it was.
    """

    @contextlib.asynccontextmanager
    async def connected(self, ws: WebSocket, client_id: str) -> AsyncIterator[None]:
        """Accept one socket and hold it in the registry for as long as it lives.

        The scaffold apps' counterpart to `pswamp_web.hub.connected_hub`, minus
        the pipeline: accept, register, and unregister on the way out however the
        handler ends.
        """
        await ws.accept()
        with self.registered(client_id, ws):
            yield

    async def send_to_client(self, client_id: str, message: BaseModel) -> None:
        """Push one message to every live socket this client holds.

        A pydantic model, not a dict, and sent through `send_state` -- the one
        serialiser in the backend. Two reasons, and the second is the one that
        bites:

        1. The model IS the published schema. Every socket payload in this repo
           is declared as a model and picked up by api_contract.py from its
           package's `WS_MESSAGE`, so a message built as a loose dict would be
           absent from the contract the web client generates its types from.
        2. `send_json` routes through `json.dumps`, which emits bare `NaN` and
           `Infinity` tokens that `JSON.parse` rejects outright. pydantic's
           serialiser does not, given the declared field types.

        A socket that fails mid-send is left to its own handler: the receive loop
        there raises on the next turn and unregisters it. So one dead connection
        cannot break delivery to this client's other sockets, and there is only
        one place a socket is removed from the registry.
        """
        for ws in self.of(client_id):
            with contextlib.suppress(Exception):
                await send_state(ws, message)


# --- the web API side of the server data architecture -------------------------------

#: Where the pipeline files are. Unset, the repo's pipelines/ folder, found from
#: this file: app/server-python/src/ is three levels below the repo root, both
#: in a checkout and in the image (which mirrors the repo at /workspace/p-SWAMP).
PIPELINES_DIR_VARIABLE = "PSWAMP_PIPELINES_DIR"
_DEFAULT_PIPELINES_DIR = Path(__file__).resolve().parents[3] / "pipelines"


def app_pipeline(app: str) -> Pipeline:
    """The app's pipeline, read from ``<pipelines dir>/<app>.toml``.

    Raises ``PipelineConfigError`` (at import of the app's package, so a bad
    file stops the server from starting, and fails the image's import check)."""
    folder = Path(os.environ.get(PIPELINES_DIR_VARIABLE, "").strip() or _DEFAULT_PIPELINES_DIR)
    return Pipeline.load(folder / f"{app}.toml")


_TRANSPORT: Transport | None = None


def transport() -> Transport:
    """The process's one transport, built on first use from ``PSWAMP_TRANSPORT``."""
    global _TRANSPORT
    if _TRANSPORT is None:
        _TRANSPORT = transport_from_env()
        where = "in this process" if _TRANSPORT.in_process else "in workers"
        logger.info("transport: %s; modules are hosted %s", _TRANSPORT.name, where)
    return _TRANSPORT


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    """Close the transport once every app is done with it (a SERVICES entry)."""
    global _TRANSPORT
    try:
        yield
    finally:
        closing, _TRANSPORT = _TRANSPORT, None
        if closing is not None:
            await closing.close()


#: Runs an app keeps at once when ``<APP>_MAX_RUNS`` is unset.
DEFAULT_MAX_RUNS = 8


def max_runs(app: str) -> int:
    """The app's run cap: ``<APP>_MAX_RUNS`` (``PMU_TEST_STREAMER_MAX_RUNS``),
    else ``DEFAULT_MAX_RUNS``. Raises ``ValueError`` for anything but a
    positive integer, at import of the app's package, so the server does not start."""
    variable = env_key(app, "MAX_RUNS")
    value = os.environ.get(variable, "").strip()
    if not value:
        return DEFAULT_MAX_RUNS
    if not value.isdigit() or int(value) < 1:
        raise ValueError(f"{variable} must be a positive whole number of runs, not {value!r}")
    logger.info("%s: at most %s runs (%s)", app, value, variable)
    return int(value)


def run_registry(pipeline: Pipeline, **options) -> PipelineRegistry[PipelineRun]:
    """An app's runs, one per client, over the process's transport. What a
    run cannot put on the transport (a command not delivered in time) goes to
    the client's tray directly. ``options`` go to ``PipelineRegistry``; the
    cap is ``<APP>_MAX_RUNS`` (``max_runs``) unless they give ``max_runs``."""
    if "max_runs" not in options:
        options["max_runs"] = max_runs(pipeline.app)
    registry: PipelineRegistry[PipelineRun] = PipelineRegistry(
        lambda client_id: PipelineRun(client_id, pipeline, transport(), on_error=report), **options
    )
    report = _to_trays(pipeline.app, registry)
    return registry


def _to_trays(app: str, registry: PipelineRegistry) -> Callable[[str, ErrorEvent], None]:
    """An ``ErrorEvent`` under a run's key, to the tray of each client
    watching that run."""

    def report(key: str, event: ErrorEvent) -> None:
        for client_id in registry.watching(key):
            HUB.publish(client_id, app, event)

    return report


#: The shared live runs ``serve_pipeline`` started, by app and source: where ``dispatch_live`` sends a
#: live source's commands, for an app that drives a source without a run of its own (the CIM graph's).
LIVE_RUNS: dict[tuple[str, str], PipelineRun] = {}


@contextlib.asynccontextmanager
async def serve_pipeline(pipeline: Pipeline, registry: PipelineRegistry) -> AsyncIterator[None]:
    """An app's lifespan. With the in-memory transport, its modules are hosted
    in this process. Each live source gets its shared run, running until
    shutdown. Its error topic is forwarded to the tray of each client whose run
    an error came from. On the way out every run stops (each says
    ``PipelineClosed``)."""
    link = transport()
    tasks = [asyncio.create_task(_forward_errors(link, pipeline.app, registry), name=f"{pipeline.app}.errors")]
    if link.in_process:
        tasks.append(asyncio.create_task(serve_hosts(pipeline.hosts(link)), name=f"{pipeline.app}.hosts"))
        await asyncio.sleep(0)  # the hosts subscribe before the live runs publish
    for task in tasks:
        task.add_done_callback(_log_a_failure)
    live_runs = await start_live_runs(pipeline, link, on_error=_to_trays(pipeline.app, registry))
    for run in live_runs:
        LIVE_RUNS[(pipeline.app, run.sources.source)] = run
    try:
        yield
    finally:
        await registry.stop_all()
        for run in live_runs:
            LIVE_RUNS.pop((pipeline.app, run.sources.source), None)
            await run.stop("shutdown")
        await cancel_and_wait(*tasks, ignore=(Exception,))


def _log_a_failure(task: asyncio.Task) -> None:
    """Say so when a task meant to run until shutdown fails. Nobody awaits it
    before then, so the failure would otherwise be seen only at shutdown."""
    if not task.cancelled() and task.exception() is not None:
        logger.error("%s failed and is not restarted; restart the server", task.get_name(), exc_info=task.exception())


async def _forward_errors(link: Transport, app: str, registry: PipelineRegistry) -> None:
    """Every ``ErrorEvent`` on ``app``'s error topic, to the tray of each client
    watching the run it came from."""
    report = _to_trays(app, registry)
    with link.subscribe(ErrorEvent, app=app, overflow=Overflow.GROW) as errors:
        async for key, event in errors:
            report(key, event)


@contextlib.asynccontextmanager
async def connected_pipeline(ws: WebSocket, registry: PipelineRegistry) -> AsyncIterator[PipelineRun | None]:
    """Accept a socket and hold its client's run while it lives; ``None`` when refused.

    Every refusal is accepted first, since a close code only reaches the browser
    on an established connection. No usable client id: closed with 1008
    (``refuse_socket``). At capacity: 1013. A run that fails to start: 1011.
    """
    client_id = read_client_id(ws)
    if client_id is None:
        await refuse_socket(ws)
        yield None
        return
    await ws.accept()
    try:
        run = await registry.acquire(client_id)
    except CapacityError:
        logger.warning("refused client %s: all %d runs are in use", client_id, registry.max_runs)
        await ws.close(code=1013)
        yield None
        return
    except Exception:
        logger.exception("the run for client %s failed to start", client_id)
        await ws.close(code=1011)
        yield None
        return
    try:
        yield run
    finally:
        registry.release(client_id)


async def push_changes(ws: WebSocket, run: PipelineRun, build: Callable[[], BaseModel]) -> None:
    """Send ``build()`` now and after every change of ``run``, until the client
    disconnects. A change is a wake-up and the message is built from current
    state, so however much changed meanwhile, one message goes."""
    with run.changes() as changes:
        try:
            await send_state(ws, build())
        except WebSocketDisconnect:
            return

        async def push() -> None:
            async for _ in changes:
                await send_state(ws, build())

        pusher = asyncio.create_task(push())
        try:
            await wait_for_disconnect(ws)
        finally:
            await cancel_and_wait(pusher, ignore=(WebSocketDisconnect,))


#: A command route's answers besides its ack; pass as ``responses=``.
COMMAND_RESPONSES: dict[int | str, dict] = {
    404: {"description": "The client has no running pipeline: its page is not open."},
    409: {"description": "The command does not apply in the pipeline's current state."},
    503: {"description": "Nothing in this deployment's pipeline takes the command (its receiver is not configured)."},
}


def dispatch_command(registry: PipelineRegistry, command: Command, log: logging.Logger) -> CommandAck:
    """Dispatch ``command`` into its client's run and acknowledge it.

    404 when the client has no run (a command never builds one); 409 when the
    player refuses it now, or when it is for a module that reads the shared
    live run the client follows, with the reason as the detail; 503 when nothing
    in the deployment's pipeline takes it (a source that is not configured). The ack means
    *accepted*: the command is queued for its receiver, and its effect arrives
    on the socket, or a refusal or failure on the error tray, carrying the
    ack's ``request_id``. A command the transport does not take within the
    outbox's deadline is reported on the tray (``run_registry``). Nothing yet
    reports one the transport took that no receiver reads (a worker that is
    not running, say).
    """
    client_id = command.client_id or ""
    run = registry.peek(client_id)
    if run is None:
        raise HTTPException(404, f"no running pipeline for client {client_id}; open the page first")
    try:
        run.dispatch(command)
    except CommandRefused as refused:
        log.info("client %s: %s refused: %s", client_id, command.name, refused)
        raise HTTPException(409, str(refused)) from refused
    except NoReceiver as missing:
        log.warning("client %s: %s has no receiver: %s", client_id, command.name, missing)
        raise HTTPException(503, str(missing)) from missing
    log.info("client %s: %s (request %s)", client_id, command.name, command.request_id)
    return CommandAck(applied=command.name, request_id=command.request_id)


def dispatch_live(app: str, source: str, command: Command, log: logging.Logger) -> CommandAck:
    """Dispatch ``command`` to the shared run of ``app``'s live source ``source``, and acknowledge it.

    503 when that source does not run in this deployment (not among ``app``'s sources); 409 when it
    refuses the command now, with the reason. As for ``dispatch_command``, the ack means *accepted*:
    what the source makes of it comes back on the transport, or a refusal on the error tray."""
    run = LIVE_RUNS.get((app, source))
    if run is None:
        raise HTTPException(503, f"no live source {source!r} runs in {app}: it is not among its sources")
    try:
        run.dispatch(command)
    except CommandRefused as refused:
        log.info("client %s: %s refused by %s: %s", command.client_id, command.name, source, refused)
        raise HTTPException(409, str(refused)) from refused
    except NoReceiver as missing:
        raise HTTPException(503, str(missing)) from missing
    log.info("client %s: %s to %s (request %s)", command.client_id, command.name, source, command.request_id)
    return CommandAck(applied=command.name, request_id=command.request_id)


# --- the player's commands ------------------------------------------------------------


class StepBody(BaseModel):
    n: int = Field(description="Frames to step; negative steps back.")


class SeekBody(BaseModel):
    at: datetime = Field(description="The instant to go to, UTC; the first frame at or after it is shown.")
    until: datetime | None = Field(default=None, description="Stop here, exclusive, UTC: play a chunk.")
    play: bool = Field(default=False, description="Also start playing.")

    @model_validator(mode="after")
    def _until_after_at(self) -> "SeekBody":
        if self.until is not None and self.until <= self.at:
            raise ValueError("until must be after at")  # a 422 here, not a 500 from SeekCommand
        return self


class SpeedBody(BaseModel):
    speed: float = Field(gt=0, le=10, description="Speed multiplier; 1 is real time.")


class SourceBody(BaseModel):
    name: str = Field(description="One of PlayerStatus.sources.")


def playback_router(
    registry: PipelineRegistry, log: logging.Logger, *, operation_prefix: str, prefix: str = "/playback"
) -> APIRouter:
    """The player's six POSTs over ``registry``'s runs, to include in an app's router.

    What: play, pause, step, seek, speed and source, at ``<prefix>/<name>``, each
    with the operation id ``<operation_prefix>_<name>``; each builds its player
    command and dispatches it (``dispatch_command``: 404, 409, 503 or an ack).
    Why: every app with a player answers the same commands the same way; the
    bodies are one set of models, so the contract has one schema for each.
    """
    router = APIRouter(prefix=prefix)

    def dispatch(command: Command) -> CommandAck:
        return dispatch_command(registry, command, log)

    @router.post("/play", operation_id=f"{operation_prefix}_play", responses=COMMAND_RESPONSES)
    async def play(client_id: ClientId) -> CommandAck:
        """Play the recording from the cursor."""
        return dispatch(PlayCommand(client_id=client_id))

    @router.post("/pause", operation_id=f"{operation_prefix}_pause", responses=COMMAND_RESPONSES)
    async def pause(client_id: ClientId) -> CommandAck:
        """Pause the recording at the cursor."""
        return dispatch(PauseCommand(client_id=client_id))

    @router.post("/step", operation_id=f"{operation_prefix}_step", responses=COMMAND_RESPONSES)
    async def step(client_id: ClientId, body: StepBody) -> CommandAck:
        """Step ``n`` frames, forward or back."""
        return dispatch(StepCommand(client_id=client_id, n=body.n))

    @router.post("/seek", operation_id=f"{operation_prefix}_seek", responses=COMMAND_RESPONSES)
    async def seek(client_id: ClientId, body: SeekBody) -> CommandAck:
        """Go to an instant in the recording; with an end, play only that chunk."""
        return dispatch(SeekCommand(client_id=client_id, **body.model_dump()))

    @router.post("/speed", operation_id=f"{operation_prefix}_speed", responses=COMMAND_RESPONSES)
    async def speed(client_id: ClientId, body: SpeedBody) -> CommandAck:
        """Change the replay speed."""
        return dispatch(SpeedCommand(client_id=client_id, speed=body.speed))

    @router.post("/source", operation_id=f"{operation_prefix}_source", responses=COMMAND_RESPONSES)
    async def source(client_id: ClientId, body: SourceBody) -> CommandAck:
        """Read another source: a recording lands paused at its start, a live feed
        is followed from now."""
        return dispatch(SwitchSourceCommand(client_id=client_id, source=body.name))

    return router
