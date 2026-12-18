# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""The PMU test streamer's web API: one POST per command, one socket for state.

Each client gets its own run of ``PIPELINE``, read from
``pipelines/pmu-test-streamer.toml``: a set of sources (the sample
recording, the live feed, the remote history), a router that steers the active
one, and the modules wherever the deployment hosts them. Each POST builds one
typed command and dispatches it: a player command is checked here (404 without a run, 409 when refused), a module command
where the module runs (a refusal comes back as an ``ErrorEvent``). The socket
pushes one ``PmuStreamState`` on connect and after every change.
"""

from __future__ import annotations

import contextlib
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, FastAPI, WebSocket
from pydantic import BaseModel, Field, model_validator
from shared import (
    COMMAND_RESPONSES,
    ClientId,
    CommandAck,
    app_pipeline,
    connected_pipeline,
    dispatch_command,
    get_logger,
    push_changes,
    run_registry,
    serve_pipeline,
)

from pswamp_core.pipeline import PipelineRun
from pswamp_models.common import Command
from pswamp_models.excursion import AutoPauseCommand, ExcursionResult
from pswamp_models.frame_stats import FrameStatsResult
from pswamp_models.player import (
    PauseCommand,
    PlayCommand,
    PlayerStatus,
    SeekCommand,
    SpeedCommand,
    StepCommand,
    SwitchSourceCommand,
)
from pswamp_models.pmu import PmuFrame, PmuHeader
from pswamp_models.range_summary import RangeSummaryResult, SummarizeRangeCommand

logger = get_logger("pmu")

#: Frames → frame stats → excursion, plus a range summary answering commands.
PIPELINE = app_pipeline("pmu-test-streamer")

REGISTRY = run_registry(PIPELINE)


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    async with serve_pipeline(PIPELINE, REGISTRY):
        yield


# --- the socket message --------------------------------------------------------------


class PmuFrameValues(BaseModel):
    """A frame without its layout: the part that changes 50 times a second. Its layout is
    ``PmuStreamState.header``, which the client keeps and which ``header_id`` names."""

    timestamp: datetime = Field(description="The PMU time of this instant.")
    mRID: str = Field(description="The stream (a PDC, a recording).")
    header_id: str = Field(description="The `PmuHeader.header_id` of the layout `values` follows.")
    values: list[float | None] = Field(description="One value per column of that layout; null where NaN.")


class PmuStreamState(BaseModel):
    """What the page renders, pushed on connect and after every change. Its parts
    are the core's messages as they are, except the frame, whose layout (four lists a
    column long, most of a frame's bytes) is sent only when it changes: see ``LayoutTracker``."""

    type: Literal["state"] = "state"
    frame: PmuFrameValues | None = Field(description="The frame at the cursor, without its layout: `header` has that.")
    header: PmuHeader | None = Field(
        description=(
            "The layout of `frame`, when it is not the one last sent on this socket (the first message, "
            "and each change of layout); null otherwise. A client keeps the last one it received, which "
            "`frame.header_id` names."
        )
    )
    player: PlayerStatus = Field(description="Where the player is and which controls apply.")
    stats: FrameStatsResult | None = Field(description="The frame statistics for (about) that frame.")
    excursion: ExcursionResult | None = Field(description="The excursion module's latest result.")
    summary: RangeSummaryResult | None = Field(description="The answer to this client's last range summary.")


class LayoutTracker:
    """The layout last sent on one socket, so that a frame's layout rides along only when it
    differs. A layout is four lists as long as the frame (135 kB of 204 kB for 600 phasors), and
    it is the same for as long as the stream is; one tracker per socket, since each client must
    be sent it once."""

    def __init__(self) -> None:
        self.header_id: str | None = None

    def split(self, frame: PmuFrame | None) -> tuple[PmuFrameValues | None, PmuHeader | None]:
        """``frame`` as its values, and its layout if this socket has not been sent it. No frame
        changes nothing: the client keeps the layout it has, as this tracker keeps the id."""
        if frame is None:
            return None, None
        header_id = frame.header.header_id
        send = None if header_id == self.header_id else frame.header
        self.header_id = header_id
        values = PmuFrameValues(timestamp=frame.timestamp, mRID=frame.mRID, header_id=header_id, values=frame.values)
        return values, send


def state_message(run: PipelineRun, layouts: LayoutTracker | None = None) -> PmuStreamState:
    """The state to push. ``layouts`` is the socket's tracker; without one every message carries its layout."""
    status = run.status()
    frame = run.frame if isinstance(run.frame, PmuFrame) else None
    values, header = (layouts or LayoutTracker()).split(frame)
    return PmuStreamState(
        frame=values,
        header=header,
        player=status,
        stats=_about(run.latest.get(FrameStatsResult), frame),
        excursion=run.latest.get(ExcursionResult),
        summary=run.latest.get(RangeSummaryResult),
    )


def _about(result, frame: PmuFrame | None):
    """``result`` if it is about ``frame``, else ``None``. A result comes back
    over the transport a little after its frame, so one up to two frames older
    still counts; one from another stream (before a seek or a switch) does not."""
    if result is None or frame is None:
        return None
    behind = (frame.timestamp - result.timestamp).total_seconds()
    return result if 0 <= behind <= 2 / frame.header.data_rate else None


# --- commands ------------------------------------------------------------------------

router = APIRouter()


def dispatch(command: Command) -> CommandAck:
    return dispatch_command(REGISTRY, command, logger)


@router.post("/playback/play", operation_id="pmu_test_streamer_play", responses=COMMAND_RESPONSES)
async def play(client_id: ClientId) -> CommandAck:
    """Play the recording from the cursor."""
    return dispatch(PlayCommand(client_id=client_id))


@router.post("/playback/pause", operation_id="pmu_test_streamer_pause", responses=COMMAND_RESPONSES)
async def pause(client_id: ClientId) -> CommandAck:
    """Pause the recording at the cursor."""
    return dispatch(PauseCommand(client_id=client_id))


class StepBody(BaseModel):
    n: int = Field(description="Frames to step; negative steps back.")


@router.post("/playback/step", operation_id="pmu_test_streamer_step", responses=COMMAND_RESPONSES)
async def step(client_id: ClientId, body: StepBody) -> CommandAck:
    """Step ``n`` frames, forward or back."""
    return dispatch(StepCommand(client_id=client_id, n=body.n))


class SeekBody(BaseModel):
    at: datetime = Field(description="The instant to go to, UTC; the first frame at or after it is shown.")
    until: datetime | None = Field(default=None, description="Stop here, exclusive, UTC: play a chunk.")
    play: bool = Field(default=False, description="Also start playing.")

    @model_validator(mode="after")
    def _until_after_at(self) -> SeekBody:
        if self.until is not None and self.until <= self.at:
            raise ValueError("until must be after at")  # a 422 here, not a 500 from SeekCommand
        return self


@router.post("/playback/seek", operation_id="pmu_test_streamer_seek", responses=COMMAND_RESPONSES)
async def seek(client_id: ClientId, body: SeekBody) -> CommandAck:
    """Go to an instant in the recording; with an end, play only that chunk."""
    return dispatch(SeekCommand(client_id=client_id, **body.model_dump()))


class SpeedBody(BaseModel):
    speed: float = Field(gt=0, le=10, description="Speed multiplier; 1 is real time.")


@router.post("/playback/speed", operation_id="pmu_test_streamer_speed", responses=COMMAND_RESPONSES)
async def speed(client_id: ClientId, body: SpeedBody) -> CommandAck:
    """Change the replay speed."""
    return dispatch(SpeedCommand(client_id=client_id, speed=body.speed))


class SourceBody(BaseModel):
    name: str = Field(description="One of PlayerStatus.sources.")


@router.post("/playback/source", operation_id="pmu_test_streamer_source", responses=COMMAND_RESPONSES)
async def source(client_id: ClientId, body: SourceBody) -> CommandAck:
    """Read another source: a recording lands paused at its start, a live feed
    is followed from now."""
    return dispatch(SwitchSourceCommand(client_id=client_id, source=body.name))


# Module commands: published as they are, and checked where the module runs.


class AutoPauseBody(BaseModel):
    enabled: bool = Field(description="Pause the player when the frequency leaves the band.")


@router.post("/excursion/auto-pause", operation_id="pmu_test_streamer_auto_pause", responses=COMMAND_RESPONSES)
async def auto_pause(client_id: ClientId, body: AutoPauseBody) -> CommandAck:
    """Tell the excursion module whether to pause the player on an excursion."""
    return dispatch(AutoPauseCommand(client_id=client_id, enabled=body.enabled))


class SummaryBody(BaseModel):
    source: str = Field(description="The recording to read: one of PlayerStatus.sources.")
    start: datetime = Field(description="Inclusive start, UTC.")
    end: datetime = Field(description="Exclusive end, UTC.")


@router.post("/summary", operation_id="pmu_test_streamer_summary", responses=COMMAND_RESPONSES)
async def summary(client_id: ClientId, body: SummaryBody) -> CommandAck:
    """Ask the range summary module to summarize a range of a recording. The
    answer arrives on the socket as ``summary``."""
    return dispatch(SummarizeRangeCommand(client_id=client_id, **body.model_dump()))


# --- the socket ----------------------------------------------------------------------


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    async with connected_pipeline(ws, REGISTRY) as run:
        if run is not None:
            layouts = LayoutTracker()  # per socket: each client is sent the layout once
            await push_changes(ws, run, lambda: state_message(run, layouts))
