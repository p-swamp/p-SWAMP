import { useMemo } from 'react'

import type { MapOverlay, OverlayBus } from '../grid-view/mapOverlay'
import { islandColor, islandName } from '../palette'
import type { Island } from './useIslandingSocket'

/** How many of an island's stations the legend names before trailing off. A
 *  genuine island is a handful of stations; the detector can also briefly
 *  report half the grid as one, and that list would cover the map. */
const MAX_STATIONS_NAMED = 6

/**
 * The islanding dashboard's overlay: the islands the detector reports.
 *
 * Each station is labelled with its island, and the legend lists them, the Qt
 * alarm view's "System", "Island 1" moved onto the map. Branches take their
 * island's colour only while the grid is split: an intact grid is drawn as the
 * Qt base layer draws it, and the palette comes in when there is an island to
 * tell apart. A branch between two islands takes the later one's colour, the
 * order the Qt view paints them in, which is what `emphasis` says.
 *
 * Opened from an alarm (`alarmUuid`), it asks the map to focus on the islands
 * that split off, once per alarm.
 *
 * Built from the islands alone, and keyed on what they say rather than on the
 * message object: every message on the islanding socket is a new object, and
 * an alarm acknowledged there must not hand the map a new overlay.
 */
export function useIslandsOverlay(
  islands: Island[] | undefined,
  alarmUuid: string | null = null,
): MapOverlay | null {
  const key = JSON.stringify(islands ?? null)
  return useMemo(
    () => buildOverlay(JSON.parse(key) as Island[] | null, alarmUuid),
    [key, alarmUuid],
  )
}

function buildOverlay(islands: Island[] | null, alarmUuid: string | null): MapOverlay | null {
  if (!islands) return null
  const split = islands.some((island) => island.index > 0)
  const buses: Record<string, OverlayBus> = {}
  for (const island of islands) {
    const frequency =
      island.mean_freq !== null ? ` · ${island.mean_freq.toFixed(3)} Hz` : ''
    for (const station of island.stations) {
      buses[station.trim()] = {
        ...(split && { color: islandColor(island.index), emphasis: island.index }),
        label: islandName(island.index) + frequency,
      }
    }
  }
  const separated = islands.filter((island) => island.index > 0)
  return {
    name: 'Islands',
    buses,
    ...(alarmUuid &&
      separated.length > 0 && {
        focus: {
          key: alarmUuid,
          buses: separated.flatMap((island) => island.stations),
        },
      }),
    legend: islands.map((island) => ({
      color: islandColor(island.index),
      label: islandName(island.index),
      detail:
        `${island.stations.length} stations` +
        (island.mean_freq !== null ? ` · ${island.mean_freq.toFixed(3)} Hz` : ''),
      names:
        island.index > 0
          ? island.stations.slice(0, MAX_STATIONS_NAMED).join(', ') +
            (island.stations.length > MAX_STATIONS_NAMED ? ', …' : '')
          : undefined,
    })),
  }
}
