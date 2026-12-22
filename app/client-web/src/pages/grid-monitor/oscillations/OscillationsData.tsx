import { type ReactNode, useMemo } from 'react'

import type { Wire } from '@/api/wire'
import { OSCILLATIONS_API_PATH } from '@/lib/servers'

import { useMonitorTime } from '../monitorTime'
import { usePastState } from '../usePastState'
import { OscillationsContext } from './oscillationsContext'
import { useOscillationsSocket } from './useOscillationsSocket'

/** Opens the oscillations socket once and shares it with the views beneath.
 *  Mounted by the oscillation dashboard, so the socket is open only while it
 *  shows. See `IslandingData` for why this is a provider. At a past time it
 *  provides the bank and its estimates as they stood then
 *  (`GET /api/oscillations/past`), in the socket's shape. */
export function OscillationsData({ children }: { children: ReactNode }) {
  const live = useOscillationsSocket()
  const time = useMonitorTime()
  const past = usePastState<Wire['OscillationState']>(OSCILLATIONS_API_PATH, time)
  const { state, status, connected } = time.mode === 'past' ? past : live
  const value = useMemo(() => ({ state, status, connected }), [state, status, connected])
  return <OscillationsContext value={value}>{children}</OscillationsContext>
}
