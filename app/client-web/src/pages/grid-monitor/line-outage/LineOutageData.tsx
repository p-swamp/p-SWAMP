import { type ReactNode, useMemo } from 'react'

import type { Wire } from '@/api/wire'
import { LINE_OUTAGE_API_PATH } from '@/lib/servers'

import { useMonitorTime } from '../monitorTime'
import { usePastState } from '../usePastState'
import { LineOutageContext } from './lineOutageContext'
import { useLineOutageSocket } from './useLineOutageSocket'

/** Opens the line-outage socket once and shares it with the views beneath. See
 *  `IslandingData` for why this is a provider rather than a hook in the page. */
export function LineOutageData({ children }: { children: ReactNode }) {
  const live = useLineOutageSocket()
  const time = useMonitorTime()
  // At a past time, the state then (`GET /api/line-outage/past`), in the socket's shape.
  const past = usePastState<Wire['LineOutageLog']>(LINE_OUTAGE_API_PATH, time)
  const { state, status, connected } = time.mode === 'past' ? past : live
  const value = useMemo(
    () => ({ state, status, connected, time }),
    [state, status, connected, time],
  )
  return <LineOutageContext value={value}>{children}</LineOutageContext>
}
