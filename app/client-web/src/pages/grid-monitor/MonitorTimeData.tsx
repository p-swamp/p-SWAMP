import { type ReactNode, useMemo } from 'react'
import { useSearchParams } from 'react-router'

import { type MonitorTime, MonitorTimeContext, parseMonitorTime } from './monitorTime'
import { usePlayerData } from './player/playerContext'

/**
 * Provides the monitor's time: a replay while this browser's player is on a
 * history, else the time in the URL (live, so far).
 *
 * The URL's part is in the URL, not in state, so that a link carries it:
 * switching dashboards keeps it (`useShellHref`), and a link someone shares
 * opens at the time they were looking at. A replay is the player's, kept on the
 * server for this browser, so a link does not carry it.
 *
 * Inside `PlayerData`.
 */
export function MonitorTimeData({ children }: { children: ReactNode }) {
  const [search] = useSearchParams()
  const linked = parseMonitorTime(search)
  const player = usePlayerData().state?.player
  const replaying = player?.mode === 'replay' ? player.source : null
  // Keyed on what the time is, not on the params or the player's status:
  // opening an alarm changes the search, and a replay's cursor moves ten
  // times a second, and neither must hand every provider a new value.
  const value = useMemo<MonitorTime>(
    () => (replaying === null ? linked : { mode: 'replay', source: replaying }),
    [linked, replaying],
  )
  return <MonitorTimeContext value={value}>{children}</MonitorTimeContext>
}
