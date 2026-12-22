import { useCallback } from 'react'
import { useNavigate, useSearchParams } from 'react-router'

import { dashboardOf } from '../dashboards'
import { ALARM_PARAM, LIVE, useShellHref, withMonitorTime } from '../monitorTime'
import type { Alarm } from './useIslandingSocket'

/**
 * Which alarm is open, kept in the URL as `?alarm=<uuid>`.
 *
 * Opening an alarm goes to the dashboard of the module that raised it
 * (`/<alarm.dashboard>?alarm=<uuid>`), where its details appear beside that
 * module's view: the alarm view is a dashboard plus an alarm. An alarm whose
 * module has no dashboard in this client yet (`dashboardOf`), or none at all,
 * opens on Overview, with the frequencies alone. The time is kept either way,
 * unless `at` moves the playhead too, in the same navigation (the time bar's
 * alarm marks do: one entry in the history, one set of fetches).
 *
 * In the URL rather than in state, so that an open alarm survives a reload and
 * can be linked to, and so that the back button closes it.
 *
 * Closing one goes back to live as well: a past time is for looking into the
 * alarm, and done with it the operator is back watching the grid now.
 */
export function useOpenAlarm() {
  const [search, setSearch] = useSearchParams()
  const navigate = useNavigate()
  const href = useShellHref()
  const uuid = search.get(ALARM_PARAM)

  const open = useCallback(
    (alarm: Pick<Alarm, 'uuid' | 'dashboard'>, at?: number) => {
      const dashboard = dashboardOf(alarm.dashboard)
      const time = at === undefined ? {} : Object.fromEntries(withMonitorTime(new URLSearchParams(), { mode: 'past', at }))
      navigate(href(dashboard ? `/${dashboard.slug}` : '/', { ...time, [ALARM_PARAM]: alarm.uuid }))
    },
    [navigate, href],
  )
  const close = useCallback(() => {
    setSearch((current) => {
      const next = withMonitorTime(current, LIVE)
      next.delete(ALARM_PARAM)
      return next
    })
  }, [setSearch])

  return { uuid, open, close }
}
