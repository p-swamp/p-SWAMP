import type { ComponentType } from 'react'

import { IslandingDashboard } from './islanding/IslandingDashboard'
import { OscillationsDashboard } from './oscillations/OscillationsDashboard'

/**
 * A module's dashboard: a view that swaps in beside the shared map, at `/<slug>`.
 *
 * `slug` is the value the server puts in `dashboard` on a status row and on an
 * alarm (`DASHBOARDS` in `grid_monitor/live.py`), so a row or an alarm links to
 * the dashboard of the module behind it. `Component` renders inside
 * `MonitorShell`'s outlet, under the map; it reads its data through the shell's
 * hooks and never opens a socket of its own.
 */
export type Dashboard = {
  slug: string
  label: string
  Component: ComponentType
}

/**
 * Every dashboard, in the order a menu would list them. App.tsx makes a route
 * of each, inside the shell.
 *
 * The server knows a slug that has no dashboard here yet (`line-outage`): it
 * still has a focused route of its own, outside the shell. `dashboardOf` tells the two apart.
 */
export const DASHBOARDS: Dashboard[] = [
  { slug: 'islanding', label: 'Islanding detection', Component: IslandingDashboard },
  { slug: 'oscillations', label: 'Oscillation monitoring', Component: OscillationsDashboard },
]

/** The dashboard with this slug, if the client has one. */
export function dashboardOf(slug: string | null | undefined): Dashboard | undefined {
  return slug ? DASHBOARDS.find((dashboard) => dashboard.slug === slug) : undefined
}
