/**
 * An open alarm's measurements, from before it was raised to now: the part
 * the live window no longer holds read from the recording, the rest live.
 * Pure, so that it is unit tested (`alarmWindow.test.ts`); the hook is
 * `useAlarmWindow`.
 */

import { ALARM_MARGIN } from '../overview.ts'

/** Times (epoch seconds) and one array of values per channel, parallel to them. */
export type Rows = { t: number[]; series: (number | null)[][] }

/** A history reply, as the server sends it (`TimeWindowHistory`). */
export type HistoryRows = {
  t: (number | null)[]
  bucket_s?: number | null
  series?: (number | null)[][] | null
  low?: (number | null)[][] | null
  high?: (number | null)[][] | null
}

/**
 * A history reply as rows to draw. A thinned reply is drawn as its envelope:
 * each bucket's least value at its start and its greatest half a bucket on,
 * so the trace sweeps the band between them.
 */
export function historyRows(reply: HistoryRows): Rows {
  const t = reply.t.map((v) => v ?? NaN)
  if (reply.series) return { t, series: reply.series.map((values) => [...values]) }
  const half = (reply.bucket_s ?? 0) / 2
  return {
    t: t.flatMap((start) => [start, start + half]),
    series: (reply.low ?? []).map((low, i) =>
      low.flatMap((least, k) => [least, reply.high?.[i]?.[k] ?? null]),
    ),
  }
}

/** The alarm's window: from `ALARM_MARGIN` before its start to as long after its end; an open alarm's has no end. */
export function alarmBounds(alarm: { t_start: number; t_end: number | null }): { start: number; end: number } {
  return {
    start: alarm.t_start - ALARM_MARGIN,
    end: alarm.t_end === null ? Infinity : alarm.t_end + ALARM_MARGIN,
  }
}

/**
 * The recorded rows up to where the live ones start, then the live ones, all
 * within `bounds`. Live wins where both have a time: it is at full rate. Where
 * the two leave a gap longer than `gap` seconds (the recording missed a
 * stretch), a row of nulls keeps the chart from joining across it.
 *
 * `null` when the two are of different channels (a selection changed while a
 * read was in flight).
 */
export function stitch(
  recorded: Rows,
  live: Rows,
  bounds: { start: number; end: number },
  gap: number,
): Rows | null {
  if (recorded.series.length !== live.series.length) return null
  const cut = live.t.find((t) => !Number.isNaN(t)) ?? Infinity
  const keepRecorded: number[] = []
  recorded.t.forEach((t, k) => {
    if (t >= bounds.start && t < cut && t <= bounds.end) keepRecorded.push(k)
  })
  const keepLive: number[] = []
  live.t.forEach((t, k) => {
    if (t >= bounds.start && t <= bounds.end) keepLive.push(k)
  })

  const lastRecorded = keepRecorded.length ? recorded.t[keepRecorded[keepRecorded.length - 1]] : null
  const firstLive = keepLive.length ? live.t[keepLive[0]] : null
  const hole = lastRecorded !== null && firstLive !== null && firstLive - lastRecorded > gap

  const t = [
    ...keepRecorded.map((k) => recorded.t[k]),
    ...(hole ? [(lastRecorded + firstLive) / 2] : []),
    ...keepLive.map((k) => live.t[k]),
  ]
  const series = recorded.series.map((channel, i) => [
    ...keepRecorded.map((k) => channel[k] ?? null),
    ...(hole ? [null] : []),
    ...keepLive.map((k) => live.series[i][k] ?? null),
  ])
  return { t, series }
}

/** An alarm's start and end, to mark on a chart's time axis. */
export function alarmMarkers(alarm: { t_start: number; t_end: number | null }): { t: number; label: string }[] {
  return [
    { t: alarm.t_start, label: 'Alarm start' },
    ...(alarm.t_end !== null ? [{ t: alarm.t_end, label: 'Alarm end' }] : []),
  ]
}
