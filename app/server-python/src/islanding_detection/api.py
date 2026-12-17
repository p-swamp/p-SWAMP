"""The Islanding detection app's web API: a run of the live grid's pipeline per client, and a socket
pushing the module's latest result. server.py mounts ``router`` under /api/islanding-detection.

The pipeline is ``grid-monitor``: the one simulation of the grid (``rtsim-from-cim``) and every module
that analyses it. This app serves it, so its lifespan starts the simulation's shared run, which
every client's run follows, and which ``cim_live`` reads too. Nothing else may serve that pipeline:
a second ``serve_pipeline`` of it would start a second simulation. The runs are the grid monitor's
(``grid_monitor.REGISTRY``), so this page and the monitor hold one run per browser."""

import contextlib
from typing import Literal

from fastapi import APIRouter, FastAPI, WebSocket
from grid_monitor import PIPELINE, REGISTRY
from pydantic import BaseModel, Field
from shared import connected_pipeline, push_changes, serve_pipeline

from pswamp_core.pipeline import PipelineRun
from pswamp_models.common import AlarmEvent
from pswamp_models.islanding_detection import IslandingDetectionResult
from pswamp_models.player import PlayerStatus


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    async with serve_pipeline(PIPELINE, REGISTRY):
        yield


class IslandingDetectionState(BaseModel):
    """Pushed on connect and after every change."""

    type: Literal["state"] = "state"
    player: PlayerStatus = Field(description="Which source is open, and where it is.")
    result: IslandingDetectionResult | None = Field(
        description="The module's latest result on what is shown now; null until the first, and again after a seek "
        "or a switch of source."
    )
    alarm: AlarmEvent | None = Field(description="The module's latest alarm event, likewise.")


def state_message(run: PipelineRun) -> IslandingDetectionState:
    """What the module says of what ``run`` shows now: nothing it said before a seek or a switch to
    another history, which would read as if it were about what is shown after it."""
    return IslandingDetectionState(
        player=run.status(),
        result=run.current(IslandingDetectionResult),
        alarm=run.current(AlarmEvent),
    )


router = APIRouter()


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    async with connected_pipeline(ws, REGISTRY) as run:
        if run is not None:
            await push_changes(ws, run, lambda: state_message(run))
