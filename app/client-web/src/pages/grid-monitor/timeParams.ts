/**
 * The monitor's time as the URL holds it: pure, so that it is unit tested
 * (`timeParams.test.ts`). `monitorTime.ts` re-exports it beside the hooks.
 *
 * Every dashboard shows the grid at a chosen time, and live is the case where
 * that time is now. Three say where it comes from:
 *
 * - `live`: the live grid, everyone's. The default.
 * - `past`: a playhead, `at`, the instant the views' window ends at, read from
 *   the live grid's recording. The URL says so (`TIME_PARAM`, `AT_PARAM`), so a
 *   link carries it. The shell's data providers pick their source from it: the
 *   live socket, or a fetch of the window ending at `at`
 *   (`doc/WIP-adr-019-plan.md`, step 5; a trial, which may become a socket
 *   that plays).
 * - `replay`: this browser's player is on a history (`source`), so the server
 *   sends this browser's replay of it on the same sockets. The player says so,
 *   not the URL: the server picks the feed by client id (`MonitorTimeData`),
 *   and it takes precedence over the URL's time.
 *
 * A dashboard never needs to know which: it reads through the providers'
 * hooks either way.
 */
export type MonitorTime =
  | { mode: 'live' }
  /** `at`: epoch seconds, the end of the window the views show. */
  | { mode: 'past'; at: number }
  | {
      mode: 'replay'
      source: string
      /** It was recorded under another grid model than the one the map draws. */
      otherGrid: boolean
    }

export const LIVE: MonitorTime = { mode: 'live' }

/** The search param naming the time's mode. Left out, the time is live. */
export const TIME_PARAM = 'time'
/** The past time's playhead, as an ISO 8601 instant: readable in a shared link. */
export const AT_PARAM = 'at'

/**
 * The search params that say which alarm is open. Not part of the time, and
 * not carried from one dashboard to the next: an alarm belongs to the
 * dashboard it was opened on.
 */
export const ALARM_PARAM = 'alarm'

let lastPast: MonitorTime | null = null

/**
 * The time in a page's search params. Anything this client does not know how
 * to show (an unknown mode, a playhead that is not an instant) reads as live.
 *
 * Returns the same object for the same time, so a provider's value changes
 * only when the time does, not whenever another search param (`alarm`) does.
 */
export function parseMonitorTime(search: URLSearchParams): MonitorTime {
  switch (search.get(TIME_PARAM)) {
    case 'past': {
      const at = Date.parse(search.get(AT_PARAM) ?? '') / 1000
      if (!Number.isFinite(at)) return LIVE
      if (lastPast?.mode !== 'past' || lastPast.at !== at) lastPast = { mode: 'past', at }
      return lastPast
    }
    default:
      return LIVE
  }
}

/** `search` with `time` written into it (live, or a replay, which is the
 *  player's and not the URL's: the params left out); the rest kept. */
export function withMonitorTime(search: URLSearchParams, time: MonitorTime): URLSearchParams {
  const params = new URLSearchParams(search)
  if (time.mode !== 'past') {
    params.delete(TIME_PARAM)
    params.delete(AT_PARAM)
  } else {
    params.set(TIME_PARAM, 'past')
    params.set(AT_PARAM, new Date(Math.round(time.at * 1000)).toISOString())
  }
  return params
}

/**
 * `at` as a `datetime-local` input holds it: the viewer's local time, to the
 * second, with no zone (`2026-12-10T14:32:05`).
 */
export function toLocalInput(at: number): string {
  const d = new Date(Math.round(at) * 1000)
  const two = (n: number) => String(n).padStart(2, '0')
  return (
    `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}` +
    `T${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())}`
  )
}

/**
 * A `datetime-local` input's value as epoch seconds, read as the viewer's
 * local time; `null` for one that is not a time (empty, half typed).
 */
export function fromLocalInput(value: string): number | null {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(value)) return null
  const at = new Date(value).getTime() / 1000 // no zone in a date-time: local, by the standard
  return Number.isFinite(at) ? at : null
}

/** `at` as a `datetime-local` input holds it in UTC: a replay's times, which the player writes in UTC. */
export function toUtcInput(at: number): string {
  return new Date(Math.round(at) * 1000).toISOString().slice(0, 19)
}

/** A `datetime-local` input's value as epoch seconds, read as UTC; `null` for one that is not a time. */
export function fromUtcInput(value: string): number | null {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(value)) return null
  const at = new Date(`${value}Z`).getTime() / 1000
  return Number.isFinite(at) ? at : null
}
