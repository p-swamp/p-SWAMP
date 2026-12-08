import { useMemo } from 'react'

import type { MapOverlay, OverlayBus } from '../grid-view/mapOverlay'
import { modeColor } from './modeColor'
import type { StableGroups } from './stableGroups'
import type { OscillationMode } from './useOscillationsSocket'

/**
 * The oscillation dashboard's overlay: the selected mode's shape on the map.
 *
 * Each station gets an arrow lying on the map, as long as its share of the
 * mode (largest 1) and pointing at its phase, in the colour of its coherent
 * group, so the areas that swing against each other show where they are.
 * Hovering a station gives its group and its share; the legend names the mode
 * and each group by its representative. Branches stay neutral.
 */
export function useModeShapeOverlay(
  mode: OscillationMode | undefined,
  stations: string[],
  groups: StableGroups | null,
): MapOverlay | null {
  return useMemo(() => {
    if (!mode || !groups) return null
    const buses: Record<string, OverlayBus> = {}
    stations.forEach((station, i) => {
      const name = station.trim()
      const magnitude = mode.shape_magnitude[i]
      const angle = mode.shape_angle_deg[i]
      const group = groups.groupOf.get(name)
      if (magnitude == null || angle == null || group === undefined) return
      buses[name] = {
        arrow: { magnitude, angleDeg: angle, color: groups.colors[group] },
        label: `Group ${group + 1} · ${magnitude.toFixed(2)} at ${angle.toFixed(0)}°`,
      }
    })
    return {
      name: 'Mode shape',
      buses,
      legend: [
        {
          color: modeColor(mode.id),
          label: `Mode ${mode.id}`,
          detail:
            `${mode.frequency_hz.toFixed(3)} Hz` +
            (mode.damping != null ? ` · ${(mode.damping * 100).toFixed(1)} %` : ''),
        },
        ...groups.representatives.map((station, g) => ({
          color: groups.colors[g],
          label: `Group ${g + 1}`,
          detail: `${[...groups.groupOf.values()].filter((x) => x === g).length} stations`,
          names: station,
        })),
      ],
    }
  }, [mode, stations, groups])
}
