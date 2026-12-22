import { use, useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router'

import type { Wire } from '@/api/wire'
import { LINE_OUTAGE_API_PATH, resolveApiUrl } from '@/lib/servers'

import { useIslandingData } from './islanding/islandingContext'
import { LineOutageContext } from './line-outage/lineOutageContext'
import { ALARM_PARAM } from './monitorTime'
import {
  contains,
  DEFAULT_WIDTH,
  type OverviewView,
  overviewSpan,
  type Span,
  spanEnd,
  widthAround,
} from './overview'
import { type TimelineEvent, timelineEvents } from './timeline'
import type { Navigator } from './useNavigator'
import { useNow } from './useNow'

/** How often a span that ends at now grows. */
export const GROW_SECONDS = 10

type Outage = Wire['LineOutageEvent']
const NO_OUTAGES: Outage[] = []
const NO_ALARMS: Wire['Alarm'][] = []

/**
 * The time bar's span and what happened in it, for the navigator's playhead
 * (`useNavigator`: the live grid's past, or a replay).
 *
 * The span is a view (`overview.ts`): a width from five minutes to a day
 * around the playhead, the open alarm's span (`?alarm=`, what it opens on when
 * there is one), or everything the past's frames cover (`recorded`); `choose` picks another.
 * Another alarm opened starts over on that alarm's span, and a playhead moved
 * out of the span (a step, a skip, a typed time) takes the span along, at the
 * same width. A span that ends at now grows every `GROW_SECONDS` while it is
 * watched; one that ended stops, and so does the clock.
 *
 * The events (`timeline.ts`) are the open alarm's start, end and operator
 * actions, from the alarm list, and the line outages of the span: read from
 * the recorded results (`GET /api/line-outage/events`) once per span in the
 * past, the replay's own log on a replay. A replay's span ends where its
 * history does, which does not move, so it does not grow.
 */
export function useTimeline(nav: Navigator): {
  span: Span
  view: OverviewView
  choose: (view: OverviewView) => void
  now: number
  alarm: Wire['Alarm'] | null
  alarms: Wire['Alarm'][]
  uuid: string | null
  events: TimelineEvent[]
} {
  const { at, covered: recorded } = nav
  const [search] = useSearchParams()
  const uuid = search.get(ALARM_PARAM)
  const { state, alarmOf } = useIslandingData()
  const alarms = state?.alarms.alarms ?? NO_ALARMS
  // The open alarm from the live list, else from the history it was opened from.
  const alarm = alarmOf(uuid)?.alarm ?? null

  // The view, and what it was chosen for. Both set during render, before anything is drawn.
  const initial = (): OverviewView => (uuid ? { kind: 'alarm' } : widthAround(at, DEFAULT_WIDTH))
  const [chosen, setChosen] = useState(() => ({ view: initial(), uuid, at }))
  // Moved on in steps, not every render: each new now is a new span, and a new overview fetch. A
  // history has an end of its own, which does not move, so its clock does not run.
  const clock = useNow(nav.limit === null ? spanEnd(chosen.view, chosen.at, alarm, recorded) : -Infinity, GROW_SECONDS)
  const now = nav.limit ?? clock
  let { view } = chosen
  if (chosen.uuid !== uuid) {
    view = initial()
    setChosen({ view, uuid, at })
  } else if (chosen.at !== at) {
    const before = overviewSpan(view, at, alarm, now, recorded)
    if (!contains(before, at)) view = widthAround(at, before.end - before.start)
    setChosen({ view, uuid, at })
  }
  const span = overviewSpan(view, at, alarm, now, recorded)
  const choose = (next: OverviewView) => setChosen({ view: next, uuid, at })

  // The past's outages are read from the recorded results; a replay's are its feed's own log.
  const recordedOutages = useOutages(span, nav.recorded)
  // Newest first in the log; `timelineEvents` sorts.
  const feedOutages = use(LineOutageContext)?.state?.events ?? NO_OUTAGES
  const outages = nav.recorded ? recordedOutages : feedOutages
  const events = useMemo(() => timelineEvents(alarm, outages), [alarm, outages])
  return { span, view, choose, now, alarm, alarms, uuid, events }
}

/** The outage events of `span`; none until they are read, when the results are not recorded, or
 *  when not `enabled`. */
function useOutages(span: Span, enabled: boolean): Outage[] {
  const request = enabled ? `${span.start}\n${span.end}` : null
  const [result, setResult] = useState<{ request: string; events: Outage[] } | null>(null)

  useEffect(() => {
    if (request === null) return
    const [start, end] = request.split('\n').map(Number)
    const query = new URLSearchParams({
      start: new Date(start * 1000).toISOString(),
      end: new Date(end * 1000).toISOString(),
    })
    const abort = new AbortController()
    fetch(resolveApiUrl(`${LINE_OUTAGE_API_PATH}/events?${query}`), { signal: abort.signal })
      .then((response) => (response.ok ? response.json() : { events: [] }))
      .then((body: Wire['LineOutageEvents']) => setResult({ request, events: body.events }))
      .catch(() => {
        if (!abort.signal.aborted) setResult({ request, events: NO_OUTAGES })
      })
    return () => abort.abort()
  }, [request])

  // While a grown span is read, the last answer stays: its times are absolute.
  return request === null ? NO_OUTAGES : (result?.events ?? NO_OUTAGES)
}
