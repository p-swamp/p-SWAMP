import { useMemo, type ReactNode } from 'react'

import { useMonitorTime } from '../monitorTime'
import { IslandingContext } from './islandingContext'
import { useIslandingSocket } from './useIslandingSocket'

/**
 * Opens the islanding socket once and shares it with the panels beneath.
 *
 * Scoping matters here. When a message arrives this component re-renders, but
 * `children` is the same element object its parent created — and the parent did
 * not re-render — so React bails out of the whole subtree. Only the components
 * that actually call `useIslandingData()` update. Hoisting the hook up into the
 * dashboard instead would re-render every panel at the sum of all four sockets'
 * rates.
 */
export function IslandingData({ children }: { children: ReactNode }) {
  const { state, status, connected, acknowledge, silence, annotate } = useIslandingSocket()
  // Live and a replay both come down this socket: the server sends this
  // browser's feed. A `past` time would pick another source here, and the
  // panels beneath read it the same way.
  const time = useMonitorTime()
  const value = useMemo(
    () => ({ state, status, connected, acknowledge, silence, annotate, time }),
    [state, status, connected, acknowledge, silence, annotate, time],
  )

  return <IslandingContext value={value}>{children}</IslandingContext>
}
