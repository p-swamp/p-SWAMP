"""Settings every server test shares."""

import os

import pytest

from pswamp_core.cim.grid import SAMPLE_GRID

# The CIM graph the streamer's frames are tied to: the sample grid, in the process, never
# Nordic44 (downloaded, and minutes to stage). A test that wants another sets its own.
os.environ.setdefault("PSWAMP_CIM_PATH", str(SAMPLE_GRID))


@pytest.fixture(autouse=True)
def _recordings(tmp_path, monkeypatch):
    """The grid monitor's recorders (pipelines/grid-monitor.toml) write to a scratch folder shared by
    every process unless told otherwise, from which one test's server would restore another's alarms:
    a folder of each test's own."""
    monkeypatch.setenv("RECORDS_DIR", str(tmp_path / "recordings"))
    monkeypatch.setenv("RESULTS_DIR", str(tmp_path / "recordings"))
