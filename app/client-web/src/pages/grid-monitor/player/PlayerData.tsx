import { type ReactNode, useMemo } from 'react'

import { PlayerContext } from './playerContext'
import { usePlayerSocket } from './usePlayerSocket'

/**
 * Opens the player socket once, for the bar and the monitor's time.
 *
 * Outermost in the shell, and on every focused route: it holds this browser's
 * run on the server, so a replay goes on while any monitor page is open.
 */
export function PlayerData({ children }: { children: ReactNode }) {
  const { state, status, connected, commands } = usePlayerSocket()
  const value = useMemo(
    () => ({ state, status, connected, commands }),
    [state, status, connected, commands],
  )
  return <PlayerContext value={value}>{children}</PlayerContext>
}
