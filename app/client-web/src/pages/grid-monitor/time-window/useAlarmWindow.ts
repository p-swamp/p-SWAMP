import { useCallback, useEffect, useRef, useState } from 'react'

import type { Wire } from '@/api/wire'
import { resolveApiUrl, TIME_WINDOW_API_PATH } from '@/lib/servers'

import { useNow } from '../useNow'
import { alarmBounds, historyRows, type Rows, stitch } from './alarmWindow'
import { useTimeWindowData } from './timeWindowContext'
import { emptyBuffer, type WindowBuffer } from './useTimeWindowSocket'

/** How often the recorded part is read again while the alarm's window grows. Well under the
 *  live window's thirty seconds, which is what covers the recording's lag behind live. */
const REREAD_SECONDS = 10
/** Points asked of the recording: an hour comes back as 1.8 s buckets. */
const POINTS = 2000
/** The shortest stretch with no sample that is drawn as a gap. */
const MIN_GAP_SECONDS = 2

/** Whether the part before the live window comes from the recording: `null` when this is not an alarm's window. */
export type Recorded = 'reading' | 'yes' | 'no' | null

type Answer = { alarm: number; keys: string; recorded: 'yes' | 'no' }

/**
 * An alarm's measurements, from a minute before it was raised to now, growing
 * while it lasts (to a minute past its end once it is over): what the live
 * window no longer holds read from the recording (`GET /api/time-window/history`,
 * thinned), the rest the live window itself, at full rate, appended as it
 * arrives. The recorded part is read again every `REREAD_SECONDS` while the
 * window grows; where the two overlap, live wins (`stitch`).
 *
 * Reads the shell's measurement window (`useTimeWindowData`) and gives the same
 * shape, so a chart draws either. At a past time, with no alarm, or until the
 * first read answers, it is that window unchanged. With no recording of the
 * frames there is nothing before the live window, and `recorded` says so.
 *
 * A trial, beside the playhead's: `doc/WIP-adr-019-plan.md`, step 5.
 */
export function useAlarmWindow(alarm: { t_start: number; t_end: number | null } | null) {
  const live = useTimeWindowData()
  const active = alarm !== null && live.time.mode === 'live'
  const bounds = alarm ? alarmBounds(alarm) : null

  const now = useNow(active && bounds ? bounds.end : -Infinity, REREAD_SECONDS)
  const keys = live.channels.map((channel) => channel.key).join('\n')
  const request =
    active && bounds && keys ? `${bounds.start}\n${Math.min(bounds.end, now)}\n${keys}` : null

  const buffer = useRef<WindowBuffer>(emptyBuffer())
  const listeners = useRef(new Set<() => void>())
  const recorded = useRef<{ start: number; keys: string; rows: Rows; gap: number } | null>(null)
  const span = useRef(bounds)
  useEffect(() => {
    span.current = bounds
  })

  // Recorded rows, then the live ones, into the buffer; and a redraw. Run when either changes.
  const rebuild = useCallback(() => {
    const rec = recorded.current
    const within = span.current
    const src = live.buffer.current
    if (!rec || !within || rec.start !== within.start) return
    if (src.channels.map((channel) => channel.key).join('\n') !== rec.keys) return
    const rows = stitch(rec.rows, { t: src.t, series: src.series }, within, rec.gap)
    if (!rows) return
    // From the first row to the last (`span` null): the window is the alarm's, not a fixed length.
    buffer.current = {
      t: rows.t,
      series: rows.series,
      channels: src.channels,
      capacity: rows.t.length,
      span: null,
      gap: rec.gap,
    }
    listeners.current.forEach((notify) => notify())
  }, [live.buffer])

  const [answer, setAnswer] = useState<Answer | null>(null)

  useEffect(() => {
    if (request === null) return
    const [start, end, ...channels] = request.split('\n')
    const query = new URLSearchParams({
      start: new Date(Number(start) * 1000).toISOString(),
      end: new Date(Number(end) * 1000).toISOString(),
      points: String(POINTS),
    })
    for (const key of channels) query.append('channels', key)
    const abort = new AbortController()
    const settle = (rows: Rows | null, bucket: number) => {
      // Filled before React hears of it: a chart handed this buffer builds from it at once.
      recorded.current = {
        start: Number(start),
        keys: channels.join('\n'),
        rows: rows ?? { t: [], series: channels.map(() => []) },
        gap: Math.max(3 * bucket, MIN_GAP_SECONDS),
      }
      rebuild()
      setAnswer({ alarm: Number(start), keys: channels.join('\n'), recorded: rows ? 'yes' : 'no' })
    }
    fetch(resolveApiUrl(`${TIME_WINDOW_API_PATH}/history?${query}`), { signal: abort.signal })
      .then(async (response) => {
        if (response.status === 404) return settle(null, 0) // the server records no frames
        if (!response.ok) throw new Error(`${response.status} ${await response.text()}`)
        const body: Wire['TimeWindowHistory'] = await response.json()
        settle(historyRows(body), body.bucket_s ?? 0)
      })
      .catch((error: unknown) => {
        if (abort.signal.aborted) return
        console.warn('alarm window:', error)
        settle(null, 0)
      })
    return () => abort.abort()
  }, [request, rebuild])

  // Each live batch is appended: the whole is joined again, a few thousand rows.
  const follow = live.subscribe
  useEffect(() => (active ? follow(rebuild) : undefined), [active, follow, rebuild])

  const subscribe = useCallback((notify: () => void) => {
    listeners.current.add(notify)
    return () => {
      listeners.current.delete(notify)
    }
  }, [])

  const stitched =
    active && bounds !== null && answer !== null && answer.alarm === bounds.start && answer.keys === keys
  return {
    buffer: stitched ? buffer : live.buffer,
    subscribe: stitched ? subscribe : live.subscribe,
    channels: live.channels,
    recorded: (stitched ? answer.recorded : active ? 'reading' : null) as Recorded,
  }
}

/** What an alarm's chart says of where its data comes from; `null` when it is not an alarm's window. */
export function alarmWindowNote(recorded: Recorded): string | null {
  switch (recorded) {
    case 'reading':
      return 'Reading the alarm from the recording…'
    case 'yes':
      return 'From a minute before the alarm: recorded, then live.'
    case 'no':
      return 'The server records no measurements: the last thirty seconds only.'
    default:
      return null
  }
}
