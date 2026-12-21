import { useCallback, useEffect, useMemo, useState } from 'react'

import type { Wire } from '@/api/wire'
import { ISLANDING_API_PATH, resolveApiUrl } from '@/lib/servers'

import type { Alarm } from './useIslandingSocket'

/** How far back the history reads at first, and how much further each "older" goes. */
export const HISTORY_STEP_SECONDS = 7 * 24 * 3600

const NONE: Alarm[] = []

/** Where a read of the history stands. `none`: the server records no alarms. */
export type HistoryStatus = 'idle' | 'reading' | 'ready' | 'none' | 'error'

export type AlarmHistory = {
  /** The recorded alarms from `since` to when they were read, newest first; empty until read. */
  alarms: Alarm[]
  /** The start of what is read, epoch seconds; `null` until asked. */
  since: number | null
  status: HistoryStatus
  /** Read the last `HISTORY_STEP_SECONDS`, unless already read. */
  read: () => void
  /** Read `HISTORY_STEP_SECONDS` further back. */
  older: () => void
}

/**
 * The live grid's recorded alarms (`GET /api/islanding/alarms/history`):
 * further back than the alarm list the socket sends, which holds the last
 * day's. Read when asked (the alarm dock's History, or an open alarm the live
 * list does not hold), from `since` to now, again whole when `older` moves
 * `since` back: a week of alarms is a few KB.
 *
 * Held by the islanding provider, so the dock's history and the alarm view
 * opened from it read one copy.
 */
export function useAlarmHistory(): AlarmHistory {
  const [since, setSince] = useState<number | null>(null)
  const [result, setResult] = useState<{ since: number; alarms: Alarm[]; status: HistoryStatus } | null>(
    null,
  )

  useEffect(() => {
    if (since === null) return
    const abort = new AbortController()
    const query = new URLSearchParams({
      start: new Date(since * 1000).toISOString(),
      end: new Date().toISOString(),
    })
    const answer = (alarms: Alarm[], status: HistoryStatus) => setResult({ since, alarms, status })
    fetch(resolveApiUrl(`${ISLANDING_API_PATH}/alarms/history?${query}`), { signal: abort.signal })
      .then(async (response) => {
        if (response.status === 404) return answer([], 'none')
        if (!response.ok) throw new Error(`${response.status} ${await response.text()}`)
        const body: Wire['AlarmList'] = await response.json()
        answer(body.alarms, 'ready')
      })
      .catch((error: unknown) => {
        if (abort.signal.aborted) return
        console.warn('alarm history:', error)
        answer([], 'error')
      })
    return () => abort.abort()
  }, [since])

  const read = useCallback(() => {
    setSince((current) => current ?? Math.floor(Date.now() / 1000) - HISTORY_STEP_SECONDS)
  }, [])
  const older = useCallback(() => {
    setSince((current) => (current ?? Math.floor(Date.now() / 1000)) - HISTORY_STEP_SECONDS)
  }, [])

  // While a wider read is in flight, the last one stays up.
  const status: HistoryStatus =
    since === null ? 'idle' : result?.since === since ? result.status : 'reading'
  const alarms = result?.alarms ?? NONE
  return useMemo(() => ({ alarms, since, status, read, older }), [alarms, since, status, read, older])
}
