import { useCallback, useEffect, useState } from 'react'

import type { Wire } from '@/api/wire'
import { resolveApiUrl, TIME_WINDOW_API_PATH } from '@/lib/servers'

import { useClock } from '../useClock'
import { alarmBounds, historyRows, type Rows } from './alarmWindow'
import { useTimeWindowData } from './timeWindowContext'

/** Points asked of the recording: an hour comes back as 1.8 s buckets. */
const POINTS = 2000
/** How often an open alarm's span is read again while it grows. */
const REREAD_SECONDS = 10
const STORAGE_KEY = 'pswamp.monitor.alarmBackdrop'

function loadShown(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEY) === 'on'
  } catch {
    return false
  }
}

/**
 * At a past time, the alarm's whole span — a minute before it to a minute
 * after it, or to now while it is open — to draw in grey behind the window
 * that was analysed at the playhead (`TimeWindowChart`'s `backdrop`): where
 * the coloured thirty seconds sit in the event.
 *
 * Read from the recording of the frames, thinned (`GET /api/time-window/history`),
 * for the same channels the window shows. An option, `shown`, kept per
 * browser; `available` says whether it applies (an alarm, a past time). Live
 * there is nothing to add: the alarm's window already runs over its span
 * (`useAlarmWindow`).
 */
export function useAlarmBackdrop(alarm: { t_start: number; t_end: number | null } | null) {
  const { time, channels } = useTimeWindowData()
  const [shown, setShownState] = useState(loadShown)
  const setShown = useCallback((next: boolean) => {
    setShownState(next)
    try {
      localStorage.setItem(STORAGE_KEY, next ? 'on' : 'off')
    } catch {
      // Not kept; the choice still applies for this page.
    }
  }, [])

  const available = alarm !== null && time.mode === 'past'
  const active = available && shown
  const bounds = alarm ? alarmBounds(alarm) : null
  const now = useClock(active && bounds ? bounds.end : -Infinity, REREAD_SECONDS)
  const keys = channels.map((channel) => channel.key).join('\n')
  const request =
    active && bounds && keys ? `${bounds.start}\n${Math.min(bounds.end, now)}\n${keys}` : null

  const [answer, setAnswer] = useState<{ request: string; rows: Rows | null } | null>(null)
  useEffect(() => {
    if (request === null) return
    const [start, end, ...wanted] = request.split('\n')
    const query = new URLSearchParams({
      start: new Date(Number(start) * 1000).toISOString(),
      end: new Date(Number(end) * 1000).toISOString(),
      points: String(POINTS),
    })
    for (const key of wanted) query.append('channels', key)
    const abort = new AbortController()
    fetch(resolveApiUrl(`${TIME_WINDOW_API_PATH}/history?${query}`), { signal: abort.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error(`${response.status} ${await response.text()}`)
        const body: Wire['TimeWindowHistory'] = await response.json()
        setAnswer({ request, rows: historyRows(body) })
      })
      .catch((error: unknown) => {
        if (abort.signal.aborted) return
        console.warn('alarm backdrop:', error)
        setAnswer({ request, rows: null })
      })
    return () => abort.abort()
  }, [request])

  // The previous answer stays drawn while an open alarm's grown span is read.
  const rows = active && answer !== null && answer.request.split('\n')[0] === request?.split('\n')[0]
    ? answer.rows
    : null
  return { rows, shown, setShown, available }
}
