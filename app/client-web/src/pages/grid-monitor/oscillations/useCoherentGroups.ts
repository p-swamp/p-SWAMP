import { useState } from 'react'

import type { ModeShape } from './groups'
import { type GroupMemory, type StableGroups, stabiliseGroups } from './stableGroups'
import type { OscillationMode } from './useOscillationsSocket'

/**
 * The coherent groups of `mode`'s shape, with colours that hold still across
 * the bank's updates (`stabiliseGroups`). Null without a mode.
 *
 * The memory is component state, updated while rendering when the shape has
 * changed (React's pattern for state derived from the previous render), so
 * the groups are ready in the same render as the mode they belong to.
 */
export function useCoherentGroups(
  mode: OscillationMode | undefined,
  stations: string[],
): StableGroups | null {
  const key = mode
    ? JSON.stringify([mode.id, stations, mode.shape_magnitude, mode.shape_angle_deg])
    : null
  const [current, setCurrent] = useState<{
    key: string | null
    memory: GroupMemory | null
    groups: StableGroups | null
  }>({ key: null, memory: null, groups: null })

  if (current.key !== key) {
    let next: typeof current = { key, memory: current.memory, groups: null }
    if (mode) {
      const shape: ModeShape = {
        stations,
        magnitude: mode.shape_magnitude,
        angleDeg: mode.shape_angle_deg,
      }
      const step = stabiliseGroups(current.memory, mode.id, shape)
      next = { key, memory: step.memory, groups: step.groups }
    }
    setCurrent(next)
    return next.groups
  }
  return current.groups
}
