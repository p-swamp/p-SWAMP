import { useMemo } from 'react'

import { islandColor, islandName } from '../palette'
import type { PhasorKeyItem } from '../phasors/PhasorsPanel'
import { useIslandingData } from './islandingContext'

/**
 * Each station's island colour, and the key that explains the colours, from
 * the islands the detector last reported: what the islanding dashboard and its
 * alarm view colour phasors and traces by, the same colours as the map's
 * overlay.
 *
 * Keyed on the islands' content, so an alarm update on the islanding socket
 * hands the views the same functions.
 */
export function useIslandColors(): {
  islandOf: (station: string) => number
  colorOf: (station: string) => string
  colorKey: PhasorKeyItem[]
} {
  const { state } = useIslandingData()
  const key = JSON.stringify(
    (state?.islanding?.islands ?? []).map((island) => [island.index, island.stations]),
  )
  return useMemo(() => {
    const islands = JSON.parse(key) as [number, string[]][]
    const byStation = new Map<string, number>()
    for (const [index, stations] of islands) {
      stations.forEach((station) => byStation.set(station.trim(), index))
    }
    const islandOf = (station: string) => byStation.get(station.trim()) ?? 0
    return {
      islandOf,
      colorOf: (station: string) => islandColor(islandOf(station)),
      colorKey: islands.map(([index]) => ({
        color: islandColor(index),
        label: islandName(index),
      })),
    }
  }, [key])
}
