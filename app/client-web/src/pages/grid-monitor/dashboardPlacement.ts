import { createContext, use } from 'react'

/**
 * Where the shell puts the active dashboard's docks: `under` the map, sharing
 * the window's height with it, or `beside` it, as a column between the map and
 * the shell's own dock column. Chosen in the grid view's title bar and kept per
 * browser.
 */
export type DashboardPlacement = 'under' | 'beside'

const STORAGE_KEY = 'pswamp.monitor.dashboardPlacement'

export function loadPlacement(): DashboardPlacement {
  try {
    return localStorage.getItem(STORAGE_KEY) === 'beside' ? 'beside' : 'under'
  } catch {
    return 'under'
  }
}

export function savePlacement(placement: DashboardPlacement): void {
  try {
    localStorage.setItem(STORAGE_KEY, placement)
  } catch {
    // Not kept; the choice still applies for this page.
  }
}

/**
 * The placement, for a dashboard laying out its docks (`DashboardGrid`).
 *
 * Split from the components so this module exports no component:
 * `react-refresh/only-export-components` is an error in this repo.
 */
export const DashboardPlacementContext = createContext<DashboardPlacement>('under')

export function useDashboardPlacement(): DashboardPlacement {
  return use(DashboardPlacementContext)
}
