import type { ReactNode } from 'react'
import { useLocation, useNavigate } from 'react-router'
import { XIcon } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

import { useDashboardPlacement } from './dashboardPlacement'
import { dashboardOf } from './dashboards'
import { LIVE, shellHref, withMonitorTime } from './monitorTime'
import { useOpenAlarm } from './islanding/useOpenAlarm'

/**
 * How a dashboard lays out its docks: side by side under the map (`columns`
 * of them from `lg` up, or three from `xl` when `wide`), one above the other
 * in the column beside it. A dock that should span the row (an open alarm)
 * takes `col-span-full`, which is harmless in the column.
 *
 * A module's dashboard has a title bar of its own, its name and a close
 * button, which goes back to the map alone (`DashboardHeader`). Overview has
 * none: it shows only while an alarm is open, and the alarm's dock closes it.
 */
export function DashboardGrid({
  wide = false,
  children,
}: {
  /** Room for a third column under the map on a wide screen. */
  wide?: boolean
  children: ReactNode
}) {
  const placement = useDashboardPlacement()
  return (
    <div
      className={cn(
        'grid min-w-0 gap-1.5',
        placement === 'under' && 'lg:grid-cols-2',
        placement === 'under' && wide && 'xl:grid-cols-3',
      )}
    >
      <DashboardHeader />
      {children}
    </div>
  )
}

/**
 * The dashboard's name, and a close button that goes to Overview with nothing
 * open. The time is kept, unless an alarm was open: closing the dashboard
 * closes it too, and closing an alarm goes back to live (`useOpenAlarm`).
 */
function DashboardHeader() {
  const { pathname, search } = useLocation()
  const navigate = useNavigate()
  const { uuid } = useOpenAlarm()
  const dashboard = dashboardOf(pathname.replace(/^\//, ''))
  if (!dashboard) return null

  const close = () => {
    const current = new URLSearchParams(search)
    navigate(shellHref('/', uuid ? withMonitorTime(current, LIVE) : current))
  }
  return (
    <div className="col-span-full flex items-center justify-between gap-2 px-1">
      <h2 className="text-xs font-medium text-muted-foreground">{dashboard.label}</h2>
      <Button
        size="icon-xs"
        variant="ghost"
        aria-label="Close the dashboard"
        title="Close the dashboard"
        onClick={close}
      >
        <XIcon />
      </Button>
    </div>
  )
}
