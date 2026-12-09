import { type ReactNode, useMemo } from 'react'

import type { Wire } from '@/api/wire'
import { PHASORS_API_PATH } from '@/lib/servers'

import { useMonitorTime } from '../monitorTime'
import { usePastState } from '../usePastState'
import { PhasorsContext } from './phasorsContext'
import { usePhasorsSocket } from './usePhasorsSocket'

/** Opens the phasor socket once and shares it with the views beneath. See
 *  `IslandingData` for why this is a provider rather than a hook in the page. */
export function PhasorsData({ children }: { children: ReactNode }) {
  const live = usePhasorsSocket()
  const time = useMonitorTime()
  // At a past time, the state then (`GET /api/phasors/past`), in the socket's shape.
  const past = usePastState<Wire['PhasorSnapshot']>(PHASORS_API_PATH, time)
  const { state, status, connected } = time.mode === 'past' ? past : live
  const value = useMemo(
    () => ({ state, status, connected, time }),
    [state, status, connected, time],
  )
  return <PhasorsContext value={value}>{children}</PhasorsContext>
}
