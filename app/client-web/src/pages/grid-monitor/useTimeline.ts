import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router'

import type { Wire } from '@/api/wire'
import { LINE_OUTAGE_API_PATH, resolveApiUrl } from '@/lib/servers'

import { useIslandingData } from './islanding/islandingContext'
import { ALARM_PARAM } from './monitorTime'
import { contains, overviewSpan, type Span, spanEnd } from './overview'
import { type TimelineEvent, timelineEvents } from './timeline'
import { useClock } from './useClock'

/** How often a span that ends at now grows. */
const GROW_SECONDS = 10

type Outage = Wire['LineOutageEvent']
const NO_OUTAGES: Outage[] = []

/**
 * The time bar's span and what happened in it, for a playhead at `at`.
 *
 * With an alarm open (`?alarm=`) the span is the alarm's, with a minute either
 * side; otherwise ten minutes before the playhead and five after, moved on only
 * when the playhead leaves it (`overview.ts`). A span that ends at now (an
 * open alarm) grows every `GROW_SECONDS` while it is watched; one that ended
 * stops, and so does the clock.
 *
 * The events (`timeline.ts`) are the open alarm's start, end and operator
 * actions, from the live alarm list, and the line outages of the span, read
 * from the recorded results (`GET /api/line-outage/events`) once per span.
 */
export function useTimeline(at: number): {
  span: Span
  alarm: Wire['Alarm'] | null
  events: TimelineEvent[]
} {
  const [search] = useSearchParams()
  const uuid = search.get(ALARM_PARAM)
  const { state } = useIslandingData()
  const alarm = state?.alarms.alarms.find((each) => each.uuid === uuid) ?? null

  const [anchor, setAnchor] = useState(at)
  const now = useClock(spanEnd(anchor, alarm), GROW_SECONDS)
  let span = overviewSpan(anchor, alarm, now)
  if (!alarm && !contains(span, at) && anchor !== at) {
    setAnchor(at) // the playhead left the span: move it on (a set during render, before anything is drawn)
    span = overviewSpan(at, null, now)
  }

  const outages = useOutages(span)
  const events = useMemo(() => timelineEvents(alarm, outages), [alarm, outages])
  return { span, alarm, events }
}

/** The outage events of `span`; none until they are read, or when the results are not recorded. */
function useOutages(span: Span): Outage[] {
  const request = `${span.start}\n${span.end}`
  const [result, setResult] = useState<{ request: string; events: Outage[] } | null>(null)

  useEffect(() => {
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
  return result?.events ?? NO_OUTAGES
}
