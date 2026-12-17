import { createContext, use, useCallback } from 'react'
import { useLocation } from 'react-router'

import { type Clock, LOCAL_CLOCK, UTC_CLOCK } from './clock'

/**
 * The time the monitor is showing the grid at.
 *
 * Every dashboard shows the grid at a chosen time, and live is the case where
 * that time is now. Two say where it comes from:
 *
 * - `live`: the live grid, everyone's. The default, and all the URL says so far.
 * - `replay`: this browser's player is on a history (`source`), so the server
 *   sends this browser's replay of it on the same sockets. The player says so,
 *   not the URL: the server picks the feed by client id (`MonitorTimeData`).
 *
 * A `past` time (a playhead, where its results come from, and the module's
 * parameters) is planned beside them, read from the URL search params
 * (`TIME_PARAM`). A dashboard never needs to know which: it reads through the
 * providers' hooks either way.
 */
export type MonitorTime =
  | { mode: 'live' }
  | {
      mode: 'replay'
      source: string
      /** It was recorded under another grid model than the one the map draws. */
      otherGrid: boolean
    }

export const LIVE: MonitorTime = { mode: 'live' }

/** The search param naming the time's mode. Left out, the time is live. */
export const TIME_PARAM = 'time'

/**
 * The time in a page's search params. Anything this client does not know how
 * to show (there is nothing but live yet) reads as live.
 *
 * Returns the same object for the same time, so a provider's value changes
 * only when the time does, not whenever another search param (`alarm`) does.
 */
export function parseMonitorTime(search: URLSearchParams): MonitorTime {
  switch (search.get(TIME_PARAM)) {
    // `past` goes here, with its playhead, source and parameters.
    default:
      return LIVE
  }
}

/**
 * The search params that say which alarm is open. Not part of the time, and
 * not carried from one dashboard to the next: an alarm belongs to the
 * dashboard it was opened on.
 */
export const ALARM_PARAM = 'alarm'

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
