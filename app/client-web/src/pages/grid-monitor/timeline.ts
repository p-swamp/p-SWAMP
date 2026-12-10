/**
 * What happened over the time bar's span, as marks on the slider and stops
 * for its next/previous buttons: the open alarm's start and clearing, the
 * operators' actions on it, and the line outages. Pure, so that it is unit
 * tested (`timeline.test.ts`).
 */

/**
 * Seconds of the window after the alarm's start, when "Show details" shows
 * it: the rest of the thirty seconds is before it, so what led up to it
 * shows too.
 */
export const EVENT_LEAD = 20

/** Where an operator's action fell: while the alarm was raised, or after it cleared (post-fault). */
export type Phase = 'active' | 'cleared'

export type TimelineEvent =
  | { t: number; kind: 'alarm-start' | 'alarm-end'; label: string }
  | { t: number; kind: 'disconnect' | 'connect'; label: string }
  | { t: number; kind: 'action'; label: string; phase: Phase }

type AlarmLike = {
  t_start: number
  t_end: number | null
  events: { t: number; type: string; message: string }[]
}

type OutageLike = { t: number; kind: 'disconnect' | 'connect'; branches: string[]; stations: string[] }

const ACTIONS: Record<string, string> = {
  acknowledge: 'Acknowledged',
  silence: 'Silenced',
  user_message: 'Note',
}

/**
 * Every event, oldest first: the alarm's start and end (when one is open),
 * each operator's action on it at the time it was taken, said to be during
 * the alarm or after it cleared, and each outage, by the branches it names.
 */
export function timelineEvents(alarm: AlarmLike | null, outages: OutageLike[]): TimelineEvent[] {
  const events: TimelineEvent[] = []
  if (alarm) {
    events.push({ t: alarm.t_start, kind: 'alarm-start', label: 'Alarm raised' })
    if (alarm.t_end !== null) events.push({ t: alarm.t_end, kind: 'alarm-end', label: 'Alarm cleared' })
    for (const entry of alarm.events) {
      const what = ACTIONS[entry.type]
      if (!what) continue // the module's own events: the start and the end, above
      const phase: Phase = alarm.t_end !== null && entry.t > alarm.t_end ? 'cleared' : 'active'
      const text = entry.message ? `${what}: ${entry.message}` : what
      events.push({
        t: entry.t,
        kind: 'action',
        phase,
        label: phase === 'cleared' ? `${text} (after it cleared)` : text,
      })
    }
  }
  for (const outage of outages) {
    const what = (outage.branches.length ? outage.branches : outage.stations).join(', ')
    events.push({
      t: outage.t,
      kind: outage.kind,
      label: `${outage.kind === 'disconnect' ? 'Out' : 'Back'}: ${what}`,
    })
  }
  return events.sort((a, b) => a.t - b.t)
}

/** Within this many seconds of an event's place, the playhead is at it: a step moves past it. */
const AT_EVENT = 0.5

/** The events the playhead is at, as a step to them leaves it: those within `AT_EVENT` of it. */
export function eventsAt(events: TimelineEvent[], at: number): TimelineEvent[] {
  return events.filter((event) => Math.abs(event.t - at) <= AT_EVENT)
}

/**
 * The playhead that shows the next event after `at` (`direction` 1) or the one
 * before (-1), at the end of the window: the playhead is the event itself, so
 * the window shows what led up to it. `null` when there is none that way.
 */
export function stepToEvent(events: TimelineEvent[], at: number, direction: 1 | -1): number | null {
  const places = events.map((event) => event.t)
  if (direction === 1) return places.find((place) => place > at + AT_EVENT) ?? null
  return places.findLast((place) => place < at - AT_EVENT) ?? null
}
