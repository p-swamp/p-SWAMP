/**
 * The time bar's overview: what span the slider covers, and the band of every
 * station's frequency over it, drawn behind the slider. Pure, so that it is
 * unit tested (`overview.test.ts`).
 */

/** An interval of epoch seconds. */
export type Span = { start: number; end: number }

/** Seconds shown before an alarm's start and after its end. */
export const ALARM_MARGIN = 60

/** The widths the slider can be zoomed to, in seconds: 5 min to a day. */
export const WIDTHS = [300, 900, 3600, 6 * 3600, 24 * 3600] as const
/** The width shown when the slider opens on no alarm. */
export const DEFAULT_WIDTH = 900

/** What is recorded: the first and last frame, as `GET /api/time-window/coverage` says. */
export type Recorded = { start: number | null; end: number | null }

/**
 * What the slider covers. `width`: so many seconds, ending at `end` (or at now,
 * if that is earlier). `alarm`: the open alarm's span. `recorded`: everything
 * the recorder of frames holds, up to now.
 */
export type OverviewView =
  | { kind: 'width'; seconds: number; end: number }
  | { kind: 'alarm' }
  | { kind: 'recorded' }

type Alarm = { t_start: number; t_end: number | null }

/** `seconds` around the playhead: two thirds of it before, one third after. */
export function widthAround(at: number, seconds: number): OverviewView {
  return { kind: 'width', seconds, end: at + seconds / 3 }
}

/**
 * The span `view` covers. An alarm's, from `ALARM_MARGIN` before its start to
 * as long after its end (an alarm not yet over ends at `now`); everything
 * recorded; or a width, which keeps its width when now cuts it short. An
 * alarm view with no alarm, or a recorded one with nothing recorded, falls
 * back to the default width around the playhead. Never past `now`, where
 * nothing is recorded.
 */
export function overviewSpan(
  view: OverviewView,
  at: number,
  alarm: Alarm | null,
  now: number,
  recorded: Recorded | null,
): Span {
  const shown = resolve(view, at, alarm, recorded)
  let span: Span
  switch (shown.kind) {
    case 'alarm':
      span = { start: alarm!.t_start - ALARM_MARGIN, end: (alarm!.t_end ?? now) + ALARM_MARGIN }
      break
    case 'recorded':
      span = { start: recorded!.start!, end: now }
      break
    case 'width': {
      const end = Math.min(shown.end, now)
      span = { start: end - shown.seconds, end }
    }
  }
  return { start: span.start, end: Math.max(Math.min(span.end, now), span.start + 1) }
}

function resolve(view: OverviewView, at: number, alarm: Alarm | null, recorded: Recorded | null): OverviewView {
  if (view.kind === 'alarm' && !alarm) return widthAround(at, DEFAULT_WIDTH)
  if (view.kind === 'recorded' && recorded?.start == null) return widthAround(at, DEFAULT_WIDTH)
  return view
}

/**
 * Where the span `view` would end were now no limit: a minute past an open
 * alarm's end (an alarm not yet over has none), never for everything
 * recorded, the end of a width. While now has not reached it, the span is
 * cut short by now and grows as time passes, so the slider refreshes it.
 */
export function spanEnd(view: OverviewView, at: number, alarm: Alarm | null, recorded: Recorded | null): number {
  const shown = resolve(view, at, alarm, recorded)
  switch (shown.kind) {
    case 'alarm':
      return (alarm!.t_end ?? Infinity) + ALARM_MARGIN
    case 'recorded':
      return Infinity
    case 'width':
      return shown.end
  }
}

/**
 * The span moved by `fraction` of its width (negative: back), as a width view
 * of the same width. Never further forward than now.
 */
export function pan(span: Span, fraction: number, now: number): OverviewView {
  const seconds = span.end - span.start
  return { kind: 'width', seconds, end: Math.min(span.end + fraction * seconds, now) }
}

/** Whether `at` lies in `span`. */
export function contains(span: Span, at: number): boolean {
  return at >= span.start && at <= span.end
}

/** A short label for a width: `5 min`, `6 h`. */
export function widthLabel(seconds: number): string {
  return seconds < 3600 ? `${Math.round(seconds / 60)} min` : `${Math.round(seconds / 3600)} h`
}

/**
 * Seconds of the 30 s window after an alarm's start, when the playhead is put
 * at the alarm: the rest of the window is before it, so its onset shows.
 */
export const AFTER_ALARM_START = 20

/** What the band marks of an alarm: when, and enough to open it and to say what it is. */
export type AlarmMark = {
  uuid: string
  app_name: string
  dashboard: string | null
  t_start: number
  t_end: number | null
  status: string
}

/**
 * The alarms to mark on `span`: the recorded ones (`GET
 * /api/islanding/alarms/history`) and the live list, one per alarm, the live
 * one's state winning (it is the newer). Those that overlap the span, an alarm
 * not over running to now; oldest first, so a later mark is drawn above.
 */
export function alarmMarks(recorded: readonly AlarmMark[], live: readonly AlarmMark[], span: Span): AlarmMark[] {
  const byUuid = new Map<string, AlarmMark>()
  for (const alarm of [...recorded, ...live]) byUuid.set(alarm.uuid, alarm)
  return [...byUuid.values()]
    .filter((alarm) => alarm.t_start <= span.end && (alarm.t_end ?? Infinity) >= span.start)
    .sort((a, b) => a.t_start - b.t_start)
}

/** A thinned (or full-rate) history reply, as the server sends it. */
export type HistoryReply = {
  bucket_s?: number | null
  t: (number | null)[]
  series?: (number | null)[][] | null
  low?: (number | null)[][] | null
  high?: (number | null)[][] | null
}

/**
 * Every channel's least and greatest value at each point in time. `step`: the
 * seconds between two points when nothing is missing (a bucket, or a frame).
 */
export type Envelope = { t: number[]; low: number[]; high: number[]; step: number }

/** Seconds between two recorded frames: the simulation's 50 frames/s. */
const FRAME_STEP = 0.02
/** Two points further apart than this are not joined: the recording has a gap there. */
const MIN_GAP = 0.2

/**
 * The band of all channels: at each time, the least of their lows and the
 * greatest of their highs. A point no channel has a value at is left out.
 */
export function envelope(reply: HistoryReply): Envelope {
  const lows = reply.low ?? reply.series ?? []
  const highs = reply.high ?? reply.series ?? []
  const out: Envelope = { t: [], low: [], high: [], step: reply.bucket_s ?? FRAME_STEP }
  reply.t.forEach((t, k) => {
    if (t == null) return
    let low = Infinity
    let high = -Infinity
    for (const channel of lows) {
      const value = channel[k]
      if (value != null && value < low) low = value
    }
    for (const channel of highs) {
      const value = channel[k]
      if (value != null && value > high) high = value
    }
    if (low === Infinity || high === -Infinity) return
    out.t.push(t)
    out.low.push(low)
    out.high.push(high)
  })
  return out
}

/**
 * The band as an SVG path in a `width` × `height` box: along the highs, back
 * along the lows, one closed shape per stretch of recording, so a gap (the
 * server was down) is left empty rather than bridged. The vertical scale fits
 * the band, with a little room. Empty when there is nothing to draw.
 */
export function bandPath(band: Envelope, span: Span, width: number, height: number): string {
  if (band.t.length === 0) return ''
  const lowest = Math.min(...band.low)
  const highest = Math.max(...band.high)
  const pad = (highest - lowest) * 0.05 || 0.01
  const x = (t: number) => ((t - span.start) / (span.end - span.start)) * width
  const y = (v: number) => height - ((v - (lowest - pad)) / (highest - lowest + 2 * pad)) * height
  const fmt = (n: number) => n.toFixed(1)
  const gap = Math.max(1.5 * band.step, MIN_GAP)
  const shapes: string[] = []
  let first = 0
  for (let k = 1; k <= band.t.length; k++) {
    if (k < band.t.length && band.t[k] - band.t[k - 1] <= gap) continue
    const run = band.t.slice(first, k).map((_, j) => first + j)
    const top = run.map((i) => `${fmt(x(band.t[i]))},${fmt(y(band.high[i]))}`)
    const bottom = run.map((i) => `${fmt(x(band.t[i]))},${fmt(y(band.low[i]))}`).reverse()
    shapes.push(`M${top.join('L')}L${bottom.join('L')}Z`)
    first = k
  }
  return shapes.join('')
}
