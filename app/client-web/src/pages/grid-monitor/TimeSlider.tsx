import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router'

import { resolveApiUrl, TIME_WINDOW_API_PATH } from '@/lib/servers'

import { useIslandingData } from './islanding/islandingContext'
import { ALARM_PARAM, useSetMonitorTime } from './monitorTime'
import { bandPath, contains, endsAtNow, envelope, type Envelope, overviewSpan, type Span } from './overview'
import { useTimeWindowData } from './time-window/timeWindowContext'
import { PAST_WINDOW_SECONDS } from './time-window/useTimeWindowHistory'

/** Buckets of the overview: finer than the slider is wide on most screens, and a few KB a channel. */
const OVERVIEW_POINTS = 600
/** How often a span that ends at now grows. */
const GROW_SECONDS = 10
/** The overview's drawing box; stretched to the slider's width. */
const BOX = { width: OVERVIEW_POINTS, height: 36 }

/**
 * The playhead over a span, with the band of every station's frequency
 * behind it: Qt's alarm time slider, as the shell's time.
 *
 * With an alarm open (`?alarm=`) the span is the alarm's, with a minute either
 * side; otherwise ten minutes before the playhead and five after, moved on only
 * when the playhead leaves it (`overview.ts`). A span that ends at now (an
 * open alarm) grows every `GROW_SECONDS` while it is watched. The overview is one fetch per
 * span, thinned by the server to `OVERVIEW_POINTS` buckets of least and
 * greatest value, so an hour costs what a minute does.
 *
 * A drag moves a marker; letting go moves the playhead, so a drag is one fetch
 * per provider, not one per pixel. A native range input, so the keyboard works.
 */
export function TimeSlider({ at }: { at: number }) {
  const setTime = useSetMonitorTime()
  const [search] = useSearchParams()
  const uuid = search.get(ALARM_PARAM)
  const { state } = useIslandingData()
  const alarm = state?.alarms.alarms.find((each) => each.uuid === uuid) ?? null

  // Moved on in steps, not every render: each new now is a new span, and a new overview fetch.
  const [now, setNow] = useState(() => Date.now() / 1000)
  const [anchor, setAnchor] = useState(at)
  let span = overviewSpan(anchor, alarm, now)
  if (!alarm && !contains(span, at) && anchor !== at) {
    setAnchor(at) // the playhead left the span: move it on (a set during render, before anything is drawn)
    span = overviewSpan(at, null, now)
  }

  // A span that ends at now (an open alarm, or a playhead near the present) grows while it is
  // watched. One that ended stops, and so does the clock: an alarm that ends meanwhile says so
  // in the live alarm list, and its span then settles a minute past its end.
  const growing = endsAtNow(alarm ? at : anchor, alarm, now)
  useEffect(() => {
    if (!growing) return
    const timer = setInterval(() => setNow(Date.now() / 1000), GROW_SECONDS * 1000)
    return () => clearInterval(timer)
  }, [growing])

  const band = useOverview(span)
  const [draft, setDraft] = useState<number | null>(null)
  const commit = () => {
    if (draft !== null && draft !== at) setTime({ mode: 'past', at: draft })
    setDraft(null)
  }
  const shown = draft ?? at
  const x = (t: number) => ((t - span.start) / (span.end - span.start)) * BOX.width
  const path = useMemo(() => (band ? bandPath(band, span, BOX.width, BOX.height) : ''), [band, span.start, span.end]) // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="flex w-full min-w-0 flex-col gap-0.5">
      <svg
        viewBox={`0 0 ${BOX.width} ${BOX.height}`}
        preserveAspectRatio="none"
        className="h-9 w-full rounded-sm bg-[#1f3f40]"
        aria-hidden
      >
        <rect
          x={x(shown - PAST_WINDOW_SECONDS)}
          width={Math.max(x(shown) - x(shown - PAST_WINDOW_SECONDS), 1)}
          height={BOX.height}
          className="fill-sky-300/20"
        />
        {/* Outlined as well as filled: a steady grid is a band of no height, and must still show. */}
        {path && (
          <path
            d={path}
            className="fill-sky-200/70 stroke-sky-200"
            strokeWidth={1}
            vectorEffect="non-scaling-stroke"
          />
        )}
        {alarm && <Marker x={x(alarm.t_start)} className="stroke-red-400" />}
        {alarm?.t_end != null && <Marker x={x(alarm.t_end)} className="stroke-red-400" dashed />}
        <Marker x={x(shown)} className="stroke-white" />
      </svg>
      <input
        type="range"
        aria-label="Time shown"
        className="w-full accent-sky-600"
        min={span.start}
        max={span.end}
        step={1}
        value={Math.min(Math.max(shown, span.start), span.end)}
        onChange={(event) => setDraft(Number(event.target.value))}
        onPointerUp={commit}
        onKeyUp={commit}
        onBlur={commit}
      />
      <div className="flex justify-between text-[10px] tabular-nums text-sky-900/70 dark:text-sky-100/60">
        <span>{new Date(span.start * 1000).toLocaleTimeString()}</span>
        <span>{band === null ? 'Reading the overview…' : band.t.length === 0 ? 'Nothing recorded in this span' : ''}</span>
        <span>{new Date(span.end * 1000).toLocaleTimeString()}</span>
      </div>
    </div>
  )
}

function Marker({ x, className, dashed = false }: { x: number; className: string; dashed?: boolean }) {
  return (
    <line
      x1={x}
      x2={x}
      y1={0}
      y2={BOX.height}
      className={className}
      strokeWidth={1.5}
      strokeDasharray={dashed ? '3 2' : undefined}
      vectorEffect="non-scaling-stroke"
    />
  )
}

/** The band of every station's frequency over `span`; `null` until the first loads, empty when nothing is recorded. */
function useOverview(span: Span): Envelope | null {
  // The catalogue of what the measurement window reads (the shell's provider).
  const { catalogue } = useTimeWindowData()
  const keys = catalogue.filter((channel) => channel.measurement === 'f').map((channel) => channel.key).join('\n')
  const request = keys ? `${span.start}\n${span.end}\n${keys}` : null
  const [result, setResult] = useState<{ request: string; band: Envelope } | null>(null)

  useEffect(() => {
    if (request === null) return
    const [start, end, ...channels] = request.split('\n')
    const query = new URLSearchParams({
      start: new Date(Number(start) * 1000).toISOString(),
      end: new Date(Number(end) * 1000).toISOString(),
      points: String(OVERVIEW_POINTS),
    })
    for (const key of channels) query.append('channels', key)
    const abort = new AbortController()
    const empty: Envelope = { t: [], low: [], high: [] }
    fetch(resolveApiUrl(`${TIME_WINDOW_API_PATH}/history?${query}`), { signal: abort.signal })
      .then((response) => (response.ok ? response.json() : null))
      .then((body) => setResult({ request, band: body ? envelope(body) : empty }))
      .catch(() => {
        if (!abort.signal.aborted) setResult({ request, band: empty })
      })
    return () => abort.abort()
  }, [request])

  // While the next span loads, the last band stays up: its times are absolute, so it is drawn
  // in place on the new span, and a growing span does not blink every `GROW_SECONDS`.
  return request === null ? null : (result?.band ?? null)
}
