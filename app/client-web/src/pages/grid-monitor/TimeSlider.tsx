import { useEffect, useMemo, useState } from 'react'

import { resolveApiUrl, TIME_WINDOW_API_PATH } from '@/lib/servers'

import { useSetMonitorTime } from './monitorTime'
import { bandPath, envelope, type Envelope, type Span } from './overview'
import type { TimelineEvent } from './timeline'
import { useChannelCatalogue } from './time-window/useChannelCatalogue'
import { PAST_WINDOW_SECONDS } from './time-window/useTimeWindowHistory'

/** Buckets of the overview: finer than the slider is wide on most screens, and a few KB a channel. */
const OVERVIEW_POINTS = 600
/** The overview's drawing box; stretched to the slider's width. */
const BOX = { width: OVERVIEW_POINTS, height: 36 }

/**
 * The playhead over a span, with the band of every station's frequency
 * behind it: Qt's alarm time slider, as the shell's time.
 *
 * The span and its events are the bar's (`useTimeline`). The overview is one
 * fetch per span, thinned by the server to `OVERVIEW_POINTS` buckets of least
 * and greatest value, so an hour costs what a minute does. Each event is a
 * mark across it, named on hover: the alarm's start (red) and clearing (red,
 * dashed), a line out (orange) or back (green, dashed), and an operator's
 * action (a flag at the top: amber while the alarm was raised, violet after
 * it cleared).
 *
 * A drag moves a marker; letting go moves the playhead, so a drag is one fetch
 * per provider, not one per pixel. A native range input, so the keyboard works.
 */
export function TimeSlider({
  at,
  span,
  events,
}: {
  at: number
  span: Span
  events: TimelineEvent[]
}) {
  const setTime = useSetMonitorTime()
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
        role="img"
        aria-label={`${events.length} events in this span`}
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
        {events.map((event, k) =>
          event.t < span.start || event.t > span.end ? null : (
            <EventMark key={k} event={event} x={x(event.t)} />
          ),
        )}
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

const EVENT_STYLE: Record<TimelineEvent['kind'], { className: string; dashed?: boolean }> = {
  'alarm-start': { className: 'stroke-red-400' },
  'alarm-end': { className: 'stroke-red-400', dashed: true },
  disconnect: { className: 'stroke-orange-400' },
  connect: { className: 'stroke-emerald-400', dashed: true },
  action: { className: '' },
}

/** One event across the overview, named on hover (a wider, invisible line takes the pointer). */
function EventMark({ event, x }: { event: TimelineEvent; x: number }) {
  const when = new Date(event.t * 1000).toLocaleTimeString()
  if (event.kind === 'action') {
    const fill = event.phase === 'active' ? 'fill-amber-300' : 'fill-violet-300'
    return (
      <g>
        <title>{`${when} ${event.label}`}</title>
        <Marker x={x} className={event.phase === 'active' ? 'stroke-amber-300/60' : 'stroke-violet-300/60'} dashed />
        {/* A flag: narrow in the stretched box, but still a mark. */}
        <rect x={x} y={0} width={6} height={8} className={fill} />
        <line x1={x} x2={x} y1={0} y2={BOX.height} stroke="transparent" strokeWidth={8} vectorEffect="non-scaling-stroke" />
      </g>
    )
  }
  const style = EVENT_STYLE[event.kind]
  return (
    <g>
      <title>{`${when} ${event.label}`}</title>
      <Marker x={x} className={style.className} dashed={style.dashed} />
      <line x1={x} x2={x} y1={0} y2={BOX.height} stroke="transparent" strokeWidth={8} vectorEffect="non-scaling-stroke" />
    </g>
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
  const catalogue = useChannelCatalogue()
  const keys = catalogue.channels.filter((channel) => channel.measurement === 'f').map((channel) => channel.key).join('\n')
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
