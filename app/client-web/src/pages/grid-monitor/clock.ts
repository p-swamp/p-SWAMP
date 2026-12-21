import { formatInstant } from '../../components/playback/time.ts'

/**
 * How the monitor's docks write the time of something, epoch seconds.
 *
 * The live grid's times are now, so the time of day where the viewer is says
 * enough. A replay's are of another day, and the player that steers it is in
 * UTC: they are written in UTC, with their date, so that a time read in a dock
 * can be typed into the player.
 */
export interface Clock {
  /** Whether times are UTC, with their date. */
  utc: boolean
  /** One instant. */
  at: (t: number) => string
  /** From one instant to another, or from one on when it has no end. */
  between: (start: number, end: number | null) => string
  /** A heading over times, with the zone when it is not the viewer's. */
  heading: (text: string) => string
}

const localTime = (t: number) => new Date(t * 1000).toLocaleTimeString(undefined, { hour12: false })

export const LOCAL_CLOCK: Clock = {
  utc: false,
  at: localTime,
  between: (start, end) => (end === null ? localTime(start) : `${localTime(start)} – ${localTime(end)}`),
  heading: (text) => text,
}

/** The viewer's date and time of day: `2025-10-02 02:00:10`, sortable as the UTC clock's is. */
function localDated(t: number): string {
  const d = new Date(t * 1000)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${localTime(t)}`
}

/**
 * The live grid's past beyond today (the alarm history): the viewer's time of
 * day, as live, with its date, since a week of alarms spans days.
 */
export const LOCAL_DATED_CLOCK: Clock = {
  utc: false,
  at: localDated,
  between: (start, end) => {
    const from = localDated(start)
    if (end === null) return from
    const to = localDated(end)
    return `${from} – ${to.slice(0, 10) === from.slice(0, 10) ? to.slice(11) : to}`
  },
  heading: (text) => text,
}

const utcTime = (t: number) => formatInstant(t * 1000, { ms: false })

export const UTC_CLOCK: Clock = {
  utc: true,
  at: utcTime,
  between: (start, end) => {
    const from = utcTime(start)
    if (end === null) return from
    const to = utcTime(end)
    // The date once, when it is the same.
    return `${from} – ${to.slice(0, 10) === from.slice(0, 10) ? to.slice(11) : to}`
  },
  heading: (text) => `${text} (UTC)`,
}

/**
 * A chart's time labels in UTC, for ticks `step` seconds apart: the first with
 * the date under it, the others the time of day.
 */
export function utcTicks(ticks: number[], step: number): string[] {
  return ticks.map((t, i) => {
    const [date, time] = formatInstant(Math.round(t * 1000), { ms: step < 1 }).split(' ')
    return i === 0 ? `${time}\n${date} UTC` : time
  })
}
