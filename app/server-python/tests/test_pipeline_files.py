"""The pipeline files in pipelines/, loaded as the server and the workers load
them: their modules through the installed entry points, their sources through the
source entry points. The loader itself is tested in core/tests/test_pipeline_config.py."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path

import pytest
import yaml  # uvicorn[standard] brings it

from pswamp_core.host import serve_hosts
from pswamp_core.pipeline import Pipeline, PipelineRun
from pswamp_core.pipeline_config import main as pipeline_config_main
from pswamp_core.transport import InMemoryTransport
from pswamp_core.util.tasks import cancel_and_wait
from pswamp_models.frame_stats import FrameStatsResult
from pswamp_models.player import PlayCommand, SpeedCommand
from pswamp_models.pmu import PmuFrame
from pswamp_modules.sample_replay.sample import DEFAULT_PATH, EPOCH

PIPELINES = Path(__file__).resolve().parents[3] / "pipelines"
SAMPLE_GRID_MODEL = "3f5e0000-0000-4000-8000-000000000001"
STREAMER = PIPELINES / "pmu-test-streamer.toml"
GRID_MONITOR = PIPELINES / "grid-monitor.toml"
SIMULATION = "rtsim-from-cim"


@pytest.fixture(autouse=True)
def no_overrides(monkeypatch):
    for variable in (
        "PMU_TEST_STREAMER_SOURCES",
        "PMU_TEST_STREAMER_DATA_CLIENTS",
        "PMU_TEST_STREAMER_CIM_REFERENCE",
        "GRID_MONITOR_SOURCES",
    ):
        monkeypatch.delenv(variable, raising=False)


@pytest.mark.parametrize("path", sorted(PIPELINES.glob("*.toml")), ids=lambda p: p.name)
def test_every_pipeline_file_loads(path):
    assert pipeline_config_main(["validate", str(path)]) == 0


def test_the_streamer_s_modules_and_sources():
    pipeline = Pipeline.load(STREAMER)
    assert pipeline.app == "pmu-test-streamer"
    assert [m.name for m in pipeline.modules] == ["frame-stats", "excursion", "range-summary"]
    assert pipeline.sources().sources == ["sample", "live"]
    assert pipeline.live_sources() == ["live"]


def test_the_grid_monitor_owns_the_one_simulation():
    pipeline = Pipeline.load(GRID_MONITOR)
    assert pipeline.app == "grid-monitor"
    assert [m.name for m in pipeline.modules] == ["islanding-detection", "line-outage", "n4sid", "mode-bank"]
    assert pipeline.live_sources() == ["rtsim"]
    assert pipeline.sources().instances["rtsim"].name == SIMULATION


# Each pipeline naming a live source starts a shared run of its own: a second TOPS engine,
# unsynchronised with the first. So no other pipeline names the simulation, in its file...
@pytest.mark.parametrize("path", sorted(set(PIPELINES.glob("*.toml")) - {GRID_MONITOR}), ids=lambda p: p.name)
def test_no_other_pipeline_starts_a_second_simulation(path):
    assert SIMULATION not in [s.name for s in Pipeline.load(path).sources().instances.values()]


# ...or in the <APP>_SOURCES a deployment replaces its sources with. GRID_MONITOR_SOURCES is the
# simulation's own pipeline's, so it may name it, and must keep it first: a run starts on its first
# source, and every browser starts on the live grid.
DEPLOYMENTS = ["docker-compose.yml", *sorted(str(p.relative_to(PIPELINES.parent)) for p in (PIPELINES.parent / "k8s").rglob("*.yaml"))]
OWN_SOURCES = "GRID_MONITOR_SOURCES"


def _sources_settings(deployment: str) -> list[tuple[str, str]]:
    """Every <APP>_SOURCES ``deployment`` sets, as (name, value): compose's ``NAME: value``, or k8s's
    ``name: NAME`` with its ``value``."""
    settings = []

    def look(node) -> None:
        if isinstance(node, dict):
            if str(node.get("name")).endswith("_SOURCES") and "value" in node:
                settings.append((node["name"], node["value"]))
            settings.extend((key, value) for key, value in node.items() if str(key).endswith("_SOURCES"))
        for child in node.values() if isinstance(node, dict) else node if isinstance(node, list) else ():
            look(child)

    for document in yaml.safe_load_all((PIPELINES.parent / deployment).read_text()):
        look(document)
    return settings


@pytest.mark.parametrize("deployment", ["docker-compose.yml", "k8s/base/p-swamp.yaml"])
def test_the_sources_settings_are_found(deployment):
    # The two tests below pass on a deployment with no settings at all, so make sure they are read.
    assert {"PMU_TEST_STREAMER_SOURCES", OWN_SOURCES} <= {name for name, _ in _sources_settings(deployment)}


@pytest.mark.parametrize("deployment", DEPLOYMENTS)
def test_no_deployment_adds_the_simulation_to_another_pipeline(deployment):
    named = [(name, value) for name, value in _sources_settings(deployment) if SIMULATION in value and name != OWN_SOURCES]
    assert named == []


@pytest.mark.parametrize("deployment", DEPLOYMENTS)
def test_a_deployment_s_grid_monitor_sources_start_with_the_simulation(deployment):
    values = [value for name, value in _sources_settings(deployment) if name == OWN_SOURCES]
    assert all(value.split(",")[0] == f"rtsim:{SIMULATION}" for value in values), values


@pytest.mark.parametrize("deployment", [*DEPLOYMENTS, "docker-compose.recording.yml"])
def test_a_deployment_s_grid_monitor_sources_keep_every_source_of_the_file(deployment):
    """GRID_MONITOR_SOURCES replaces the file's sources: a deployment may add to them (the remote
    history, a recorder of frames), and dropping one drops what it does. Without `records` the alarm
    list does not survive a restart and has no history; without `results` there is no past."""
    file = Pipeline.load(GRID_MONITOR).sources().instances
    wanted = {f"{name}:{source.name}" for name, source in file.items()}
    for value in (value for name, value in _sources_settings(deployment) if name == OWN_SOURCES):
        assert wanted <= set(value.split(",")), f"{deployment} drops {sorted(wanted - set(value.split(',')))}"


def test_the_grid_monitor_replays_a_history_beside_the_simulation(monkeypatch):
    monkeypatch.setenv(OWN_SOURCES, f"rtsim:{SIMULATION},history:synthetic-history")
    pipeline = Pipeline.load(GRID_MONITOR)
    assert pipeline.sources().sources == ["rtsim", "history"]
    assert pipeline.live_sources() == ["rtsim"]  # still one simulation, and one shared run


def test_the_environment_still_names_the_streamer_s_sources(monkeypatch, tmp_path):
    pipeline = Pipeline.load(STREAMER)
    short = tmp_path / "short.txt"
    short.write_text("\n".join(DEFAULT_PATH.read_text().splitlines()[:10]))
    monkeypatch.setenv("PMU_TEST_STREAMER_SOURCES", "rec:sample-replay")
    monkeypatch.setenv("REC_PATH", str(short))  # the source's own {NAME}_{SETTING}
    configured = pipeline.sources()
    assert configured.sources == ["rec"] and len(configured.active.recording.frames) == 2


async def test_the_streamer_s_frames_carry_the_cim_reference(monkeypatch):
    pipeline = Pipeline.load(STREAMER)
    first = await anext(await pipeline.sources().consume())
    assert first.header.cimReferenceId == SAMPLE_GRID_MODEL  # the grid in the CIM graph (conftest)
    monkeypatch.setenv("PMU_TEST_STREAMER_CIM_REFERENCE", "none")
    assert (await anext(await pipeline.sources().consume())).header.cimReferenceId is None


async def test_a_streamer_run_plays_the_sample_through_frame_stats():
    pipeline = Pipeline.load(STREAMER)
    transport = InMemoryTransport()
    hosts = asyncio.create_task(serve_hosts(pipeline.hosts(transport)))
    run = PipelineRun("client-1", pipeline, transport)
    await run.start()
    try:
        assert run.router.status().sources == ["sample", "live"]
        assert run.latest.get(PmuFrame).timestamp == EPOCH + timedelta(seconds=0.05)  # shown while paused
        run.dispatch(SpeedCommand(speed=10))
        run.dispatch(PlayCommand())
        for _ in range(200):
            stats = run.latest.get(FrameStatsResult)
            if stats is not None and stats.result.n_stations == 5:
                break
            await asyncio.sleep(0.01)
        assert stats.result.n_stations == 5 and 49 < stats.result.mean_frequency_hz < 51
    finally:
        await run.stop()
        await cancel_and_wait(hosts)
