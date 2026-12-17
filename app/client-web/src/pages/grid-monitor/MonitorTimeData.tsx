import { type ReactNode, useEffect, useMemo, useRef } from 'react'
import { useSearchParams } from 'react-router'

import { ALARM_PARAM, type MonitorTime, MonitorTimeContext, parseMonitorTime } from './monitorTime'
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
 * Another source has an alarm list of its own, so a switch closes the alarm
 * that is open: its id would name nothing there, and open it again on the way
 * back.
 *
 * Inside `PlayerData`.
 */
export function MonitorTimeData({ children }: { children: ReactNode }) {
  const [search, setSearch] = useSearchParams()
  const linked = parseMonitorTime(search)
  const { state } = usePlayerData()
  const player = state?.player
  const otherGrid = state?.other_grid === true
  const replaying = player?.mode === 'replay' ? player.source : null
  const source = player?.source
  const before = useRef<string | undefined>(undefined)
  useEffect(() => {
    if (source === undefined) return // not known yet, which is no switch
    const switched = before.current !== undefined && before.current !== source
    before.current = source
    if (!switched || !search.has(ALARM_PARAM)) return
    const next = new URLSearchParams(search)
    next.delete(ALARM_PARAM)
    setSearch(next, { replace: true })
  }, [source, search, setSearch])
  // Keyed on what the time is, not on the params or the player's status:
  // opening an alarm changes the search, and a replay's cursor moves ten
  // times a second, and neither must hand every provider a new value.
  const value = useMemo<MonitorTime>(
    () => (replaying === null ? linked : { mode: 'replay', source: replaying, otherGrid }),
    [linked, replaying, otherGrid],
  )
  return <MonitorTimeContext value={value}>{children}</MonitorTimeContext>
}
