"""The grid-monitor pipeline's runs, one per browser.

What: ``REGISTRY``, every client's run of the grid-monitor pipeline (``live.PIPELINE``), at most
``GRID_MONITOR_MAX_RUNS``. A run starts on the pipeline's first source, the simulation, and follows
its shared run; a browser that switches to a history replays it in its own run.

Why one registry: the islanding detection app's page and the grid monitor's player hold the same
browser's run, so they see and steer one run, and an error from it reaches that browser's tray once.
The islanding detection app serves the pipeline (``serve_pipeline(PIPELINE, REGISTRY)``): its
lifespan starts the simulation, and stops these runs on the way out.
"""

from __future__ import annotations

from shared import run_registry

from .live import PIPELINE

__all__ = ["REGISTRY"]

REGISTRY = run_registry(PIPELINE)
