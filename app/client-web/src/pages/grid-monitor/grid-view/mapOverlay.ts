import { createContext, use, useEffect } from 'react'

/** What the overlay says about one bus, by station name. */
export type OverlayBus = {
  /** Colour of the bus's branches. A branch between two coloured buses takes
   *  the colour of the one with the higher `emphasis`. */
  color?: string
  /** Which of two coloured ends wins a branch between them; 0 if left out. */
  emphasis?: number
  /** Shown beside the station's name when the pointer is over it. */
  label?: string
  /** An arrow drawn from the bus, flat on the map: a mode shape's component
   *  at this station, say. */
  arrow?: OverlayArrow
}

/**
 * An arrow from a bus, lying in the map's plane: in 2D as drawn, in 3D at the
 * bus's height, foreshortened with the map. Angles are as on a phasor diagram:
 * 0° points east and positive angles turn anticlockwise (towards north).
 */
export type OverlayArrow = {
  /** Length as a share of the longest arrow there is room for, 0–1. Values
   *  above 1 are drawn at 1. */
  magnitude: number
  angleDeg: number
  color: string
}

/** What the overlay says about one branch, by name. Wins over its buses. */
export type OverlayBranch = {
  color?: string
}

/** One line of the legend laid over the map's bottom-left corner. */
export type OverlayLegendItem = {
  color: string
  label: string
  /** Muted text after the label: counts, a value. */
  detail?: string
  /** Monospace text after that: names of stations, say. */
  names?: string
}

/**
 * What the active dashboard asks the shared map to draw over the base grid.
 *
 * The map draws the grid in the CIM graph, plus at most one overlay: the one
 * the dashboard on screen publishes (`usePublishMapOverlay`). With none, as on
 * Overview, the map is neutral. The map never reads a module's data itself, so
 * a new dashboard marks what matters to it here rather than in the renderer.
 *
 * Stations are matched by name, trimmed, as everywhere else on the map.
 */
export type MapOverlay = {
  /** What the overlay shows, as the Layers list names it: "Islands". */
  name: string
  buses?: Record<string, OverlayBus>
  branches?: Record<string, OverlayBranch>
  legend?: OverlayLegendItem[]
  /**
   * Buses the dashboard would like the camera to show: the map flies to fit
   * them, and offers a way back. A request, not a command: it is acted on once
   * per `key` (an alarm's id, say), so an update to the overlay does not fly
   * the camera again, and the user can undo it or move away.
   */
  focus?: { key: string; buses: string[] }
}

/**
 * The overlay the map draws, and the setter a dashboard publishes through.
 * Two contexts, so that publishing re-renders the map and not the publisher.
 *
 * Split from the provider component so this module exports no component:
 * `react-refresh/only-export-components` is an error in this repo.
 */
export const MapOverlayContext = createContext<MapOverlay | null>(null)
export const SetMapOverlayContext = createContext<
  ((overlay: MapOverlay | null) => void) | null
>(null)

/** The active dashboard's overlay, or null for a neutral map. */
export function useMapOverlay(): MapOverlay | null {
  return use(MapOverlayContext)
}

/**
 * Publish `overlay` to the shared map for as long as the calling component is
 * mounted, and take it down after. One publisher at a time: a dashboard.
 *
 * Memoize the overlay on what it is made of. A new object is a new overlay,
 * and the map redraws its styles for it.
 */
export function usePublishMapOverlay(overlay: MapOverlay | null): void {
  const set = use(SetMapOverlayContext)
  if (set === null) {
    throw new Error('usePublishMapOverlay must be used inside <MapOverlayData>')
  }
  useEffect(() => {
    set(overlay)
    return () => set(null)
  }, [set, overlay])
}
