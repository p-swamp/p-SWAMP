import { type ReactNode, useMemo } from 'react'
import { useSearchParams } from 'react-router'

import { MonitorTimeContext, parseMonitorTime } from './monitorTime'

/**
 * Reads the monitor's time from the URL and provides it to the shell.
 *
 * In the URL, not in state, so that a link carries it: switching dashboards
 * keeps the time (`useShellHref`), and a link someone shares opens at the time
 * they were looking at.
 */
export function MonitorTimeData({ children }: { children: ReactNode }) {
  const [search] = useSearchParams()
  const time = parseMonitorTime(search)
  // Keyed on the parsed time, not on the params: opening an alarm changes the
  // search but not the time, and must not hand every provider a new value.
  const value = useMemo(() => time, [time])
  return <MonitorTimeContext value={value}>{children}</MonitorTimeContext>
}
