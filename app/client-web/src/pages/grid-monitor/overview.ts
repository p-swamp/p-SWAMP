/**
 * The time bar's overview: what span the slider covers, and the band of every
 * station's frequency over it, drawn behind the slider. Pure, so that it is
 * unit tested (`overview.test.ts`).
 */

/** An interval of epoch seconds. */
export type Span = { start: number; end: number }

/** Seconds shown before an alarm's start and after its end. */
export const ALARM_MARGIN = 60
/** With no alarm open: seconds before the playhead, and after it. */
export const BEFORE_PLAYHEAD = 600
export const AFTER_PLAYHEAD = 300

/**
 * The span the slider covers. An open alarm's, from `ALARM_MARGIN` before its
 * start to as long after its end (an alarm not yet over ends at `now`);
 * otherwise around the playhead. Never past `now`, where nothing is recorded.
 */
export function overviewSpan(
  at: number,
  alarm: { t_start: number; t_end: number | null } | null,
  now: number,
): Span {
  const span = alarm
    ? { start: alarm.t_start - ALARM_MARGIN, end: (alarm.t_end ?? now) + ALARM_MARGIN }
    : { start: at - BEFORE_PLAYHEAD, end: at + AFTER_PLAYHEAD }
  return { start: span.start, end: Math.max(Math.min(span.end, now), span.start + 1) }
}

/**
 * Whether the span is cut short by `now`: an open alarm, or a playhead near the
 * present. Such a span grows as time passes, so the slider refreshes it.
 */
export function endsAtNow(
  at: number,
  alarm: { t_start: number; t_end: number | null } | null,
  now: number,
): boolean {
  const end = alarm ? (alarm.t_end ?? Infinity) + ALARM_MARGIN : at + AFTER_PLAYHEAD
  return end >= now
}

/** Whether `at` lies in `span`. */
export function contains(span: Span, at: number): boolean {
  return at >= span.start && at <= span.end
}

/** A thinned (or full-rate) history reply, as the server sends it. */
export type HistoryReply = {
  t: (number | null)[]
  series?: (number | null)[][] | null
  low?: (number | null)[][] | null
  high?: (number | null)[][] | null
}

/** Every channel's least and greatest value at each point in time. */
export type Envelope = { t: number[]; low: number[]; high: number[] }

/**
 * The band of all channels: at each time, the least of their lows and the
 * greatest of their highs. A point no channel has a value at is left out.
 */
export function envelope(reply: HistoryReply): Envelope {
  const lows = reply.low ?? reply.series ?? []
  const highs = reply.high ?? reply.series ?? []
  const out: Envelope = { t: [], low: [], high: [] }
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
 * along the lows. The vertical scale fits the band, with a little room.
 * Empty when there is nothing to draw.
 */
export function bandPath(band: Envelope, span: Span, width: number, height: number): string {
  if (band.t.length === 0) return ''
  const lowest = Math.min(...band.low)
  const highest = Math.max(...band.high)
  const pad = (highest - lowest) * 0.05 || 0.01
  const x = (t: number) => ((t - span.start) / (span.end - span.start)) * width
  const y = (v: number) => height - ((v - (lowest - pad)) / (highest - lowest + 2 * pad)) * height
  const fmt = (n: number) => n.toFixed(1)
  const top = band.t.map((t, k) => `${fmt(x(t))},${fmt(y(band.high[k]))}`)
  const bottom = band.t.map((t, k) => `${fmt(x(t))},${fmt(y(band.low[k]))}`).reverse()
  return `M${top.join('L')}L${bottom.join('L')}Z`
}
