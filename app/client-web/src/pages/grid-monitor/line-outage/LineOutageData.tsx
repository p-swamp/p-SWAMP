import { type ReactNode, useMemo } from 'react'

import { useMonitorTime } from '../monitorTime'
import { LineOutageContext } from './lineOutageContext'
import { useLineOutageSocket } from './useLineOutageSocket'

/** Opens the line-outage socket once and shares it with the views beneath. See
 *  `IslandingData` for why this is a provider rather than a hook in the page. */
export function LineOutageData({ children }: { children: ReactNode }) {
  const { state, status, connected } = useLineOutageSocket()
  const time = useMonitorTime()
  const value = useMemo(
    () => ({ state, status, connected, time }),
    [state, status, connected, time],
  )
  return <LineOutageContext value={value}>{children}</LineOutageContext>
}
