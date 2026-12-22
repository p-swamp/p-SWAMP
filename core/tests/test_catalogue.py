"""The Kafka topic catalogue, built from the repo's own pipeline files."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from pswamp_core import catalogue as catalogue_module
from pswamp_core.catalogue import CatalogueError, build_catalogue, dumps
from pswamp_models.common import MissingExample
from pswamp_models.pmu import PmuFrame

PIPELINES = Path(__file__).resolve().parents[2] / "pipelines"


@pytest.fixture(scope="module")
def catalogue() -> dict:
    return build_catalogue(PIPELINES)


def topic(catalogue: dict, app: str, name: str) -> dict:
    return next(entry for entry in catalogue["apps"][app]["topics"] if entry["topic"] == f"{app}.{name}")


def test_every_pipeline_file_is_an_app(catalogue):
    assert set(catalogue["apps"]) == {path.stem for path in PIPELINES.glob("*.toml")}


def test_the_live_grid_s_frames_go_from_the_simulation_to_the_modules(catalogue):
    frames = topic(catalogue, "grid-monitor", "pmu.frame")
    assert frames["message"] == "PmuFrame"
    assert frames["role"] == "data"
    # The simulation, and the pipeline's two recorders (ADR-019), each a history a browser may replay.
    assert frames["producers"] == ["source records", "source results", "source rtsim"]
    assert frames["consumers"] == ["islanding-detection", "line-outage", "mode-bank", "n4sid"]
    assert "live.<source>" in frames["on_kafka"]


def test_a_module_s_result_names_its_producer_and_its_readers(catalogue):
    stats = topic(catalogue, "pmu-test-streamer", "frame.stats.result")
    assert stats["role"] == "result"
    assert stats["producers"] == ["frame-stats"]
    assert stats["consumers"] == ["excursion", "the run (web API)"]


def test_every_command_has_exactly_one_receiver(catalogue):
    for app in catalogue["apps"].values():
        for entry in app["topics"]:
            if entry["role"] == "command":
                assert len(entry["consumers"]) == 1, entry
                assert "the web API" in entry["producers"], entry


def test_a_live_source_s_command_is_keyed_by_its_shared_run(catalogue):
    trip = topic(catalogue, "grid-monitor", "trip.branch.command")
    assert trip["consumers"] == ["the run (web API): source rtsim, on its shared run (key live.rtsim)"]


def test_a_command_says_whether_it_acts_on_the_real_grid_or_only_the_simulation(catalogue):
    assert topic(catalogue, "grid-monitor", "operate.switch.command")["acts_on"] == "grid"
    assert topic(catalogue, "grid-monitor", "trip.branch.command")["acts_on"] == "simulation"
    assert topic(catalogue, "pmu-test-streamer", "seek.command")["acts_on"] == "replay"
    assert topic(catalogue, "pmu-test-streamer", "auto.pause.command")["acts_on"] == "module"
    assert "acts_on" not in topic(catalogue, "grid-monitor", "pmu.frame")
    assert set(catalogue["acts_on"]) == {"grid", "simulation", "replay", "module"}
    assert catalogue["messages"]["ShortCircuitCommand"]["acts_on"] == "simulation"


def test_a_command_that_does_not_say_what_it_acts_on_is_refused(monkeypatch):
    from pswamp_models.rtsim import TripBranchCommand

    monkeypatch.setattr(TripBranchCommand, "acts_on", None)
    with pytest.raises(CatalogueError, match="TripBranchCommand does not say what it acts on"):
        build_catalogue(PIPELINES)


def test_every_topic_s_message_is_described_with_its_schema_and_an_example(catalogue):
    messages, defs = catalogue["messages"], catalogue["$defs"]
    for app in catalogue["apps"].values():
        for entry in app["topics"]:
            message = messages[entry["message"]]
            assert entry["topic"].endswith("." + message["topic"])
            assert message["examples"], entry["message"]
            assert message["schema"]["$ref"].removeprefix("#/$defs/") in defs
    assert messages["PmuFrame"]["package"] == "pswamp_models.pmu"
    assert messages["SeekCommand"]["version"] == "v2"
    assert messages["FrameStatsResult"]["description"]  # from its module's docstring: it has none of its own


def test_the_transport_facts_are_the_kafka_transport_s(catalogue):
    from pswamp_core.transport.kafka import LIVE_TOPIC_CONFIGS

    assert catalogue["transport"]["topic_config"] == LIVE_TOPIC_CONFIGS
    assert catalogue["transport"]["partitions"] == 1


def test_it_is_deterministic(catalogue):
    assert dumps(build_catalogue(PIPELINES)) == dumps(catalogue)


def test_a_deployment_s_environment_changes_nothing(catalogue, monkeypatch):
    monkeypatch.setenv("GRID_MONITOR_EXTRA_MODULES", "frame-stats")
    monkeypatch.setenv("PMU_TEST_STREAMER_SOURCES", "sample:sample-replay")
    assert dumps(build_catalogue(PIPELINES)) == dumps(catalogue)
    assert os.environ["GRID_MONITOR_EXTRA_MODULES"] == "frame-stats"  # put back afterwards


def test_a_message_without_an_example_is_refused(monkeypatch):
    real = catalogue_module.examples_of

    def without_pmu_frame(model):
        if model is PmuFrame:
            raise MissingExample("PmuFrame.mRID has no example")
        return real(model)

    monkeypatch.setattr(catalogue_module, "examples_of", without_pmu_frame)
    with pytest.raises(CatalogueError, match=r"no example for PmuFrame \(PmuFrame\.mRID has no example\)"):
        build_catalogue(PIPELINES)
