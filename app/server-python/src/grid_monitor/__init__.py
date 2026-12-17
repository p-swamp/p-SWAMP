"""The grid monitor's backend: the main window's panels, over the live grid.

Every panel is a view of a run of the grid-monitor pipeline (``pipelines/grid-monitor.toml``: the
simulation of the grid in the CIM graph, and the modules that analyse it): the shared run, which
``live.LIVE`` follows for the whole process, or, for a browser replaying a history, its own run,
which a feed of its own follows (``feeds.FEEDS``; a panel reads ``feed_for(client_id)``). This
package exports the followers' ``lifespan`` and no router: server.py enters it as a service, before
the apps, and mounts its page packages -- app_status, grid, time_window, phasors, islanding,
line_outage, oscillations, player -- as apps of their own, at the slugs the web client's grid monitor
uses. ``feeds.REGISTRY`` holds each browser's run of the pipeline, which the islanding detection app
serves.

The wire shapes are ``pswamp_web.wire``'s, which the web client's types are generated from.
"""

from .feeds import FEEDS, REGISTRY, feed_for, lifespan
from .live import LIVE, PIPELINE, VIEWS

__all__ = ["FEEDS", "LIVE", "PIPELINE", "REGISTRY", "VIEWS", "feed_for", "lifespan"]
