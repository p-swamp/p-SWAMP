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
from pydantic import BaseModel, Field
from shared import (
    COMMAND_RESPONSES,
    ClientId,
    CommandAck,
    app_pipeline,
    connected_pipeline,
    dispatch_command,
    get_logger,
    playback_router,
    push_changes,
    run_registry,
    serve_pipeline,
)

from pswamp_core.pipeline import PipelineRun
from pswamp_models.common import Command
from pswamp_models.excursion import AutoPauseCommand, ExcursionResult
from pswamp_models.frame_stats import FrameStatsResult
from pswamp_models.player import PlayerStatus
from pswamp_models.pmu import PmuFrame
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


class PmuStreamState(BaseModel):
    """What the page renders, pushed on connect and after every change. Its parts
    are the core's messages as they are, so the browser's types are generated
    from the same classes."""

    type: Literal["state"] = "state"
    frame: PmuFrame | None = Field(description="The frame at the cursor, with its layout.")
    player: PlayerStatus = Field(description="Where the player is and which controls apply.")
    stats: FrameStatsResult | None = Field(description="The frame statistics for (about) that frame.")
    excursion: ExcursionResult | None = Field(description="The excursion module's latest result.")
    summary: RangeSummaryResult | None = Field(description="The answer to this client's last range summary.")


def state_message(run: PipelineRun) -> PmuStreamState:
    status = run.status()
    frame = run.frame if isinstance(run.frame, PmuFrame) else None
    return PmuStreamState(
        frame=frame,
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


# The player's commands: the shared ones, under /playback.
router.include_router(playback_router(REGISTRY, logger, operation_prefix="pmu_test_streamer"))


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
            await push_changes(ws, run, lambda: state_message(run))
