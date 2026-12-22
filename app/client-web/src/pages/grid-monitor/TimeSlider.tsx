import { ChevronLeftIcon, ChevronRightIcon } from 'lucide-react'
import { type ReactNode, useEffect, useMemo, useState } from 'react'
import { useLocation } from 'react-router'

import { ISLANDING_API_PATH, resolveApiUrl, TIME_WINDOW_API_PATH } from '@/lib/servers'
import { cn } from '@/lib/utils'

import { useOpenAlarm } from './islanding/useOpenAlarm'
import {
  type AlarmMark,
  alarmMarks,
  bandPath,
  contains,
  envelope,
  type Envelope,
  pan,
  type Span,
  WIDTHS,
  widthAround,
  widthLabel,
} from './overview'
import { EVENT_LEAD, type TimelineEvent } from './timeline'
import { useTimeWindowData } from './time-window/timeWindowContext'
import { PAST_WINDOW_SECONDS } from './time-window/useTimeWindowHistory'
import type { Navigator } from './useNavigator'
import { GROW_SECONDS, type useTimeline } from './useTimeline'

/** Buckets of the overview: finer than the slider is wide on most screens, and a few KB a channel. */
const OVERVIEW_POINTS = 600
/** The overview's drawing box; stretched to the slider's width. */
const BOX = { width: OVERVIEW_POINTS, height: 36 }
/** How far a pan moves the span: half of it, so each keeps some of what was shown. */
const PAN_FRACTION = 0.5
const NO_MARKS: AlarmMark[] = []

/**
 * The playhead over a span, with the band of every station's frequency
 * behind it: Qt's alarm time slider, as the shell's time. The same for the
 * live grid's past and for a replay; what moves the playhead and where the
 * band is read from is the navigator's (`useNavigator`).
 *
 * The span and its events are the bar's (`useTimeline`), chosen above the
 * band: a width from five minutes to a day around the playhead, the open
 * alarm's span, or everything the past's frames cover (`recorded`, from
 * `GET /api/time-window/coverage`: whichever source holds them, a recorder
 * or a remote history); the arrows pan it by half its width.
 * What lies before the first recorded frame is shaded. The
 * overview is one fetch per span, thinned by the server to `OVERVIEW_POINTS`
 * buckets of least and greatest value, so a day costs what a minute does; a
 * gap in the recording is a gap in the band.
 *
 * Every alarm that overlaps the span is marked on the band: a tick at its
 * start and a strip for as long as it lasted (`AlarmMarks`), strong for the
 * dashboard showing (every alarm, on Overview) and faint for the others. A
 * mark is a button: it opens the alarm on its dashboard, with the playhead at
 * its start.
 *
 * Each event is a mark across the band, named on hover: the open alarm's start
 * (red) and clearing (red, dashed), a line out (orange) or back (green,
 * dashed), and an operator's action (a flag at the top: amber while the alarm
 * was raised, violet after it cleared).
 *
 * A drag moves a marker; letting go moves the playhead, so a drag is one fetch
 * per provider, not one per pixel. A native range input, so the keyboard works.
 */
export function TimeSlider({ nav, timeline }: { nav: Navigator; timeline: ReturnType<typeof useTimeline> }) {
  const { at, covered: recorded, utc } = nav
  const { span, view, choose, now, alarm, alarms, uuid, events } = timeline

  const { band, loading, refused } = useOverview(span, nav.source)
  const recordedAlarms = useAlarmHistory(span, nav.recorded)
  const marks = useMemo(
    () => alarmMarks(recordedAlarms, alarms, span),
    [recordedAlarms, alarms, span.start, span.end], // eslint-disable-line react-hooks/exhaustive-deps
  )
  const [draft, setDraft] = useState<number | null>(null)
  const commit = () => {
    if (draft !== null && draft !== at) nav.go(draft)
    setDraft(null)
  }
  const shown = draft ?? at
  // A pan can leave the playhead out of the span; the range input would then sit at an edge as if
  // it were there, so it is dimmed and the label says which way the playhead is.
  const outside = draft === null && !contains(span, at)
  const x = (t: number) => ((t - span.start) / (span.end - span.start)) * BOX.width
  const path = useMemo(() => (band ? bandPath(band, span, BOX.width, BOX.height) : ''), [band, span.start, span.end]) // eslint-disable-line react-hooks/exhaustive-deps

  const isWidth = (seconds: number) =>
    view.kind === 'width' && Math.abs(span.end - span.start - seconds) < 1
  const firstRecorded = recorded?.start ?? null

  return (
    <div className="flex w-full min-w-0 flex-col gap-0.5">
      <div className="flex flex-wrap items-center gap-1" role="toolbar" aria-label="Span of the time slider">
        <SpanButton label="Earlier" onClick={() => choose(pan(span, -PAN_FRACTION, now))}>
          <ChevronLeftIcon className="size-3.5" />
        </SpanButton>
        {WIDTHS.map((seconds) => (
          <SpanButton
            key={seconds}
            label={`${widthLabel(seconds)} around the time shown`}
            pressed={isWidth(seconds)}
            onClick={() => choose(widthAround(at, seconds))}
          >
            {widthLabel(seconds)}
          </SpanButton>
        ))}
        {alarm && (
          <SpanButton label="The open alarm's span" pressed={view.kind === 'alarm'} onClick={() => choose({ kind: 'alarm' })}>
            Alarm
          </SpanButton>
        )}
        {firstRecorded !== null && (
          <SpanButton
            label="Everything recorded"
            pressed={view.kind === 'recorded'}
            onClick={() => choose({ kind: 'recorded' })}
          >
            All
          </SpanButton>
        )}
        <SpanButton label="Later" disabled={span.end >= now} onClick={() => choose(pan(span, PAN_FRACTION, now))}>
          <ChevronRightIcon className="size-3.5" />
        </SpanButton>
      </div>
      <div className="relative">
        <svg
          viewBox={`0 0 ${BOX.width} ${BOX.height}`}
          preserveAspectRatio="none"
          className="h-9 w-full rounded-sm bg-[#1f3f40]"
          aria-hidden
        >
          {firstRecorded !== null && firstRecorded > span.start && (
            // Before the first recorded frame: nothing to show there, and nothing ever will be.
            <rect x={0} width={Math.min(x(firstRecorded), BOX.width)} height={BOX.height} className="fill-black/40" />
          )}
          <rect
            x={x(shown - PAST_WINDOW_SECONDS)}
            width={Math.max(x(shown) - x(shown - PAST_WINDOW_SECONDS), 1)}
            height={BOX.height}
            className="fill-sky-300/20"
          />
          {/* Outlined as well as filled: a steady grid is a band of no height, and must still show. */}
          {path && (
            <path
              data-testid="time-slider-band"
              d={path}
              className="fill-sky-200/70 stroke-sky-200"
              strokeWidth={1}
              vectorEffect="non-scaling-stroke"
            />
          )}
          {events.map((event, k) =>
            event.t < span.start || event.t > span.end ? null : (
              <EventMark key={k} event={event} x={x(event.t)} utc={utc} />
            ),
          )}
          {!outside && <Marker x={x(shown)} className="stroke-white" />}
        </svg>
        <AlarmMarks marks={marks} span={span} openUuid={uuid} nav={nav} />
      </div>
      <input
        type="range"
        aria-label="Time shown"
        className={cn('w-full accent-sky-600', outside && 'opacity-40')}
        // Whole seconds: with `step` 1 a browser snaps the value to `min` plus whole steps, and a span
        // cut short by now starts at a fraction of one, which would move the playhead off its second.
        min={Math.floor(span.start)}
        max={Math.ceil(span.end)}
        step={1}
        value={Math.min(Math.max(shown, Math.floor(span.start)), Math.ceil(span.end))}
        onChange={(event) => setDraft(Number(event.target.value))}
        onPointerUp={commit}
        onKeyUp={commit}
        onBlur={commit}
      />
      <div className="flex justify-between text-[10px] tabular-nums text-sky-900/70 dark:text-sky-100/60">
        <span>{edgeLabel(span.start, span, utc)}</span>
        <span className="flex gap-2">
          {loading && <span>Reading the overview…</span>}
          {!loading && refused && <span>{refused}</span>}
          {!loading && !refused && band?.t.length === 0 && <span>Nothing recorded in this span</span>}
          {outside && <span>{at > span.end ? 'The time shown is later →' : '← The time shown is earlier'}</span>}
        </span>
        <span>{edgeLabel(span.end, span, utc)}</span>
      </div>
    </div>
  )
}

/** An end of the span: the time, and the date too when the span runs over more than one day. */
function edgeLabel(t: number, span: Span, utc: boolean): string {
  if (utc) {
    const iso = (s: number) => new Date(s * 1000).toISOString()
    const oneDay = iso(span.start).slice(0, 10) === iso(span.end).slice(0, 10)
    return oneDay ? iso(t).slice(11, 19) : `${iso(t).slice(0, 10)} ${iso(t).slice(11, 19)}`
  }
  const date = new Date(t * 1000)
  const oneDay = new Date(span.start * 1000).toDateString() === new Date(span.end * 1000).toDateString()
  return oneDay ? date.toLocaleTimeString() : date.toLocaleString()
}

/** A time on the band, named on hover: the date and time, in UTC or the viewer's. */
function whenLabel(t: number, utc: boolean, withDate: boolean): string {
  if (utc) {
    const iso = new Date(t * 1000).toISOString()
    return withDate ? `${iso.slice(0, 10)} ${iso.slice(11, 19)} UTC` : `${iso.slice(11, 19)} UTC`
  }
  const date = new Date(t * 1000)
  return withDate ? date.toLocaleString() : date.toLocaleTimeString()
}

/**
 * The alarms over the band, as buttons laid over it: a tick at the start and a
 * strip to the end (to the span's end, for one not over). Positioned in
 * percent of the span, so they stretch with the band.
 */
function AlarmMarks({
  marks,
  span,
  openUuid,
  nav,
}: {
  marks: AlarmMark[]
  span: Span
  openUuid: string | null
  nav: Navigator
}) {
  const { open } = useOpenAlarm()
  const { pathname } = useLocation()
  const showing = pathname.replace(/^\//, '') // '' on Overview, where every alarm is the dashboard's
  const percent = (t: number) => ((Math.min(Math.max(t, span.start), span.end) - span.start) / (span.end - span.start)) * 100
  return (
    <div className="pointer-events-none absolute inset-0">
      {marks.map((alarm) => {
        const left = percent(alarm.t_start)
        const right = percent(alarm.t_end ?? span.end)
        const strong = showing === '' || alarm.dashboard === showing
        const when = whenLabel(alarm.t_start, nav.utc, true)
        const label = `${alarm.app_name} alarm at ${when}${alarm.t_end === null ? ', not over' : ''}`
        return (
          <button
            key={alarm.uuid}
            type="button"
            aria-label={label}
            title={`${label} (${alarm.status}): open it`}
            onClick={() => {
              // In the past, the alarm and the time are one navigation. On a replay the time is the
              // player's, moved by a seek beside it.
              if (nav.role === 'past') open(alarm, alarm.t_start + EVENT_LEAD)
              else {
                open(alarm)
                nav.go(alarm.t_start + EVENT_LEAD)
              }
            }}
            style={{ left: `${left}%`, width: `${right - left}%` }}
            className={cn(
              'group pointer-events-auto absolute inset-y-0 min-w-1.5 -translate-x-px border-l-2 border-red-400 hover:bg-red-400/15 focus-visible:outline-2 focus-visible:outline-white',
              !strong && 'opacity-40 hover:opacity-100',
            )}
          >
            {/* The strip: how long it lasted, at the top, out of the band's way. */}
            <span
              className={cn(
                'block h-1.5 w-full bg-red-400/50 group-hover:bg-red-400',
                alarm.uuid === openUuid && 'bg-red-400',
              )}
            />
          </button>
        )
      })}
    </div>
  )
}

function SpanButton({
  label,
  pressed,
  disabled = false,
  onClick,
  children,
}: {
  label: string
  pressed?: boolean
  disabled?: boolean
  onClick: () => void
  children: ReactNode
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      aria-pressed={pressed}
      disabled={disabled}
      onClick={onClick}
      className={cn(
        'flex h-5 items-center rounded-sm border border-sky-300 px-1.5 text-[10px] tabular-nums transition-colors disabled:opacity-40 dark:border-sky-900/60',
        pressed
          ? 'bg-sky-700 text-white dark:bg-sky-600'
          : 'bg-background/60 text-sky-950 hover:bg-sky-100 dark:text-sky-100 dark:hover:bg-sky-900/40',
      )}
    >
      {children}
    </button>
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
function EventMark({ event, x, utc }: { event: TimelineEvent; x: number; utc: boolean }) {
  const when = whenLabel(event.t, utc, false)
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

/**
 * The band of every station's frequency over `span`: `null` until the first
 * loads, empty when nothing is recorded. `loading` while a span other than
 * the last one shown is read (a zoom, a pan), not while one grows: a long
 * span takes seconds to read, and its band would otherwise just sit there.
 */
function useOverview(
  span: Span,
  source: string | null,
): { band: Envelope | null; loading: boolean; refused: string | null } {
  // The catalogue of what the measurement window reads (the shell's provider).
  const { catalogue } = useTimeWindowData()
  const keys = catalogue.filter((channel) => channel.measurement === 'f').map((channel) => channel.key).join('\n')
  const request = keys ? `${source ?? ''}\n${span.start}\n${span.end}\n${keys}` : null
  const [result, setResult] = useState<{
    request: string
    start: number
    band: Envelope
    refused: string | null
  } | null>(null)

  useEffect(() => {
    if (request === null) return
    const [name, start, end, ...channels] = request.split('\n')
    const query = new URLSearchParams({
      start: new Date(Number(start) * 1000).toISOString(),
      end: new Date(Number(end) * 1000).toISOString(),
      points: String(OVERVIEW_POINTS),
    })
    // A replay's band is read from the history it plays; the past's from whichever holds its frames.
    if (name) query.set('source', name)
    for (const key of channels) query.append('channels', key)
    const abort = new AbortController()
    const empty: Envelope = { t: [], low: [], high: [], step: 1 }
    const read = async () => {
      const response = await fetch(resolveApiUrl(`${TIME_WINDOW_API_PATH}/history?${query}`), { signal: abort.signal })
      if (response.ok) return { band: envelope(await response.json()), refused: null }
      // A history that does not thin as it reads refuses a long span (413), and says why.
      const detail = response.status === 413 ? ((await response.json()) as { detail?: string }).detail : undefined
      return { band: empty, refused: detail ? `Too long to draw: ${detail}` : null }
    }
    read()
      .then((answer) => setResult({ request, start: Number(start), ...answer }))
      .catch(() => {
        if (!abort.signal.aborted) setResult({ request, start: Number(start), band: empty, refused: null })
      })
    return () => abort.abort()
  }, [request])

  // While the next span loads, the last band stays up: its times are absolute, so it is drawn
  // in place on the new span, and a growing span does not blink every `GROW_SECONDS`.
  if (request === null) return { band: null, loading: false, refused: null }
  const moved = result === null || Math.abs(result.start - span.start) > 1.5 * GROW_SECONDS
  return {
    band: result?.band ?? null,
    loading: result?.request !== request && moved,
    refused: result?.request === request ? result.refused : null,
  }
}

/**
 * The alarms recorded over `span` (`GET /api/islanding/alarms/history`), read
 * again when the span moves by a minute or more, not every time it grows.
 * Empty until it answers, when the pipeline records no alarms (a 404), and
 * when not `enabled` (a replay, whose alarms are its feed's alone): the alarm
 * list is still marked.
 */
function useAlarmHistory(span: Span, enabled: boolean): AlarmMark[] {
  const start = Math.floor(span.start / 60) * 60
  const end = Math.ceil(span.end / 60) * 60
  const [alarms, setAlarms] = useState<AlarmMark[]>([])
  useEffect(() => {
    if (!enabled) return
    const query = new URLSearchParams({
      start: new Date(start * 1000).toISOString(),
      end: new Date(end * 1000).toISOString(),
    })
    const abort = new AbortController()
    fetch(resolveApiUrl(`${ISLANDING_API_PATH}/alarms/history?${query}`), { signal: abort.signal })
      .then((response) => (response.ok ? (response.json() as Promise<{ alarms: AlarmMark[] }>) : { alarms: [] }))
      .then((body) => setAlarms(body.alarms))
      .catch(() => {})
    return () => abort.abort()
  }, [start, end, enabled])
  return enabled ? alarms : NO_MARKS
}
