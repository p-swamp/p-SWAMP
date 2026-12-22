import { createContext, use, useCallback } from 'react'
import { useLocation, useSearchParams } from 'react-router'

import { type Clock, LOCAL_CLOCK, UTC_CLOCK } from './clock'
import { ALARM_PARAM, LIVE, type MonitorTime, withMonitorTime } from './timeParams'

// The time as the URL holds it is pure, and tested on its own (`timeParams.ts`).
export {
  ALARM_PARAM,
  AT_PARAM,
  fromLocalInput,
  fromUtcInput,
  LIVE,
  type MonitorTime,
  parseMonitorTime,
  TIME_PARAM,
  toLocalInput,
  toUtcInput,
  withMonitorTime,
} from './timeParams'

/**
 * A link within the monitor that keeps the time.
 *
 * Every other search param is carried over, so whatever the time grows to
 * hold travels with it without this needing to know; the open alarm is the
 * one that is dropped, and `extra` sets params of the link's own (an alarm to
 * open, say).
 */
export function shellHref(
  path: string,
  current: URLSearchParams,
  extra: Record<string, string> = {},
): string {
  const params = new URLSearchParams(current)
  params.delete(ALARM_PARAM)
  for (const [key, value] of Object.entries(extra)) params.set(key, value)
  const query = params.toString()
  return query ? `${path}?${query}` : path
}

/** `shellHref` against the current page's search params. */
export function useShellHref(): (
  path: string,
  extra?: Record<string, string>,
) => string {
  const { search } = useLocation()
  return useCallback(
    (path, extra) => shellHref(path, new URLSearchParams(search), extra),
    [search],
  )
}

/**
 * The shell's time, provided by `MonitorTimeData` from the URL and the player.
 *
 * Live by default, for a provider mounted with no `MonitorTimeData` above it.
 *
 * Split from the provider component so this module exports no component:
 * `react-refresh/only-export-components` is an error in this repo.
 */
export const MonitorTimeContext = createContext<MonitorTime>(LIVE)

export function useMonitorTime(): MonitorTime {
  return use(MonitorTimeContext)
}

/** How the docks write times now: the viewer's own on the live grid, UTC with
 *  the date on a replay. */
export function useClock(): Clock {
  return useMonitorTime().mode === 'replay' ? UTC_CLOCK : LOCAL_CLOCK
}

/**
 * Move the monitor to another time: a navigation, so the back button returns
 * to the time before. The open alarm stays open, since it is not the time.
 */
export function useSetMonitorTime(): (time: MonitorTime) => void {
  const [, setSearch] = useSearchParams()
  return useCallback(
    (time) => setSearch((current) => withMonitorTime(current, time)),
    [setSearch],
  )
}
