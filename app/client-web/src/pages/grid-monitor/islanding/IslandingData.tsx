import { useMemo, type ReactNode } from 'react'

import type { Wire } from '@/api/wire'
import { ISLANDING_API_PATH } from '@/lib/servers'

import { useMonitorTime } from '../monitorTime'
import { usePastState } from '../usePastState'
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
 *
 * At a past time the assessment is the one in force then
 * (`GET /api/islanding/past`), and the alarm list stays live: it is what an
 * operator acts on now. So the status is the socket's, which the alarm list
 * needs, either way.
 */
export function IslandingData({ children }: { children: ReactNode }) {
  const live = useIslandingSocket()
  const { status, connected, acknowledge, silence, annotate } = live
  // Live and a replay both come down this socket: the server sends this
  // browser's feed. A past time reads the assessment from the recording.
  const time = useMonitorTime()
  const past = usePastState<Wire['IslandingPast']>(ISLANDING_API_PATH, time)
  const state = useMemo(
    () =>
      time.mode === 'past' && live.state
        ? { ...live.state, islanding: past.state?.islanding ?? null }
        : live.state,
    [time.mode, live.state, past.state],
  )
  const value = useMemo(
    () => ({ state, status, connected, acknowledge, silence, annotate, time }),
    [state, status, connected, acknowledge, silence, annotate, time],
  )

  return <IslandingContext value={value}>{children}</IslandingContext>
}
