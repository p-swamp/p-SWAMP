import { useCallback, useEffect, useMemo, type ReactNode } from 'react'
import { useSearchParams } from 'react-router'

import type { Wire } from '@/api/wire'
import { ISLANDING_API_PATH } from '@/lib/servers'

import { ALARM_PARAM, useMonitorTime } from '../monitorTime'
import { usePastState } from '../usePastState'
import { findAlarm } from './findAlarm'
import { IslandingContext } from './islandingContext'
import { useAlarmHistory } from './useAlarmHistory'
import { useIslandingSocket } from './useIslandingSocket'

/**
 * Opens the islanding socket once and shares it with the panels beneath.
 *
 * Scoping matters here. When a message arrives this component re-renders, but
 * `children` is the same element object its parent created — and the parent did
 * not re-render — so React bails out of the whole subtree. Only the components
 * that actually call `useIslandingData()` update. Hoisting the hook up into the
 * dashboard instead would re-render every panel at the sum of all four sockets'
 * rates.
 *
 * At a past time the assessment is the one in force then
 * (`GET /api/islanding/past`), and the alarm list stays live: it is what an
 * operator acts on now. So the status is the socket's, which the alarm list
 * needs, either way.
 *
 * It also holds the live grid's alarm history (`useAlarmHistory`), and finds
 * an alarm by id in the list or there (`alarmOf`): an alarm opened from the
 * history, or by a link to one older than the list, opens as any other, read
 * only. On a replay the list is the replay's, and the history is not asked.
 */
export function IslandingData({ children }: { children: ReactNode }) {
  const live = useIslandingSocket()
  const { status, connected, acknowledge, silence, annotate } = live
  // Live and a replay both come down this socket: the server sends this
  // browser's feed. A past time reads the assessment from the recording.
  const time = useMonitorTime()
  const past = usePastState<Wire['IslandingPast']>(ISLANDING_API_PATH, time)
  const state = useMemo(
    () =>
      time.mode === 'past' && live.state
        ? { ...live.state, islanding: past.state?.islanding ?? null }
        : live.state,
    [time.mode, live.state, past.state],
  )
  const history = useAlarmHistory()
  const listed = live.state?.alarms.alarms
  const alarmOf = useCallback(
    (uuid: string | null) => findAlarm(uuid, listed, history.alarms, time.mode === 'replay'),
    [listed, history.alarms, time.mode],
  )
  // An open alarm the list does not hold (a link, a reload of one opened from the history): look in
  // the history, once the list has come and does not have it.
  const [search] = useSearchParams()
  const openUuid = search.get(ALARM_PARAM)
  const missing = openUuid !== null && listed !== undefined && time.mode !== 'replay' && !listed.some((alarm) => alarm.uuid === openUuid)
  const readHistory = history.read
  useEffect(() => {
    if (missing) readHistory()
  }, [missing, readHistory])

  const value = useMemo(
    () => ({ state, status, connected, acknowledge, silence, annotate, time, history, alarmOf }),
    [state, status, connected, acknowledge, silence, annotate, time, history, alarmOf],
  )

  return <IslandingContext value={value}>{children}</IslandingContext>
}
