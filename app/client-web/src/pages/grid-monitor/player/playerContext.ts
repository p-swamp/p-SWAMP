import { createContext, use } from 'react'

import type { usePlayerSocket } from './usePlayerSocket'

export type PlayerValue = ReturnType<typeof usePlayerSocket>

/**
 * This browser's player, read by the bar that steers it and by
 * `MonitorTimeData`, which says what the monitor shows.
 *
 * Split from the provider component so this module exports no component:
 * `react-refresh/only-export-components` is an error in this repo.
 */
export const PlayerContext = createContext<PlayerValue | null>(null)

export function usePlayerData(): PlayerValue {
  const value = use(PlayerContext)
  if (value === null) {
    throw new Error('usePlayerData must be used inside <PlayerData>')
  }
  return value
}
