import type { ReactNode } from 'react'
import { HistoryIcon, XIcon } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

import { Panel } from '../Panel'
import { useMonitorTime, useSetMonitorTime } from '../monitorTime'
import { useDashboardPlacement } from '../dashboardPlacement'
import { AlarmDetails } from './AlarmDetails'
import { AlarmView } from './AlarmView'
import { useIslandingData } from './islandingContext'
import type { Alarm } from './useIslandingSocket'
import { useOpenAlarm } from './useOpenAlarm'

/** Seconds of the window after the alarm's start, when it is shown: the rest is before it. */
const AFTER_START = 20

/** Where "Show details" puts the playhead: `AFTER_START` past the alarm's start, but never past
 *  now, which an alarm raised less than that ago would (and its window would end where nothing is
 *  recorded yet). */
function detailsAt(alarm: Alarm): number {
  return Math.min(alarm.t_start + AFTER_START, Math.floor(Date.now() / 1000))
}

/**
 * One alarm, opened — the Qt main window's "Alarm details" dock, which sits
 * at the bottom of the window and holds an `AlarmHandlingDialogue`.
 *
 * The same two halves: on the left who raised the alarm, its event log and the
 * operator's actions; on the right the view that belongs to the application
 * that raised it.
 *
 * Shown by a dashboard while an alarm is open on it (`?alarm=<uuid>`, see
 * `useOpenAlarm`): the alarm view is the dashboard plus this dock. Closing it
 * takes the alarm out of the URL, and the time back to live (on a replay, back
 * to the player's history, which the URL does not hold), and leaves the
 * dashboard as it was. "Show details" moves the shell's time to the alarm's
 * start instead: the thirty seconds around it at full rate, as the views
 * showed them then, stepped and slid from the shell's time bar.
 *
 * Under the map the two halves sit side by side, in a dock of its own
 * height; in the narrow column beside the map the view goes below the
 * details, as wide as the column, and the dock is as tall as both.
 *
 * The alarm is looked up in the live list by id rather than handed in, so the
 * dock keeps up with events landing on it — and renders nothing once the alarm
 * has gone, the store being bounded.
 */
export function AlarmDetailsDock({
  className,
  view,
}: {
  className?: string
  /** The right-hand side, for a dashboard whose own docks already show the
   *  alarm's data (the oscillation dashboard's traces). `AlarmView` if left
   *  out. */
  view?: (alarm: Alarm) => ReactNode
}) {
  const { status, connected, acknowledge, silence, annotate, alarmOf } = useIslandingData()
  const { uuid, close } = useOpenAlarm()
  const beside = useDashboardPlacement() === 'beside'
  const setTime = useSetMonitorTime()
  const replay = useMonitorTime().mode === 'replay'
  const found = alarmOf(uuid)
  if (!found) return null
  const { alarm, live } = found

  return (
    <Panel
      title="Alarm details"
      status={status}
      ready={connected}
      fill={!beside}
      // A height of its own rather than a share of the dashboard's.
      className={cn(!beside && 'lg:h-[272px] lg:flex-none', className)}
      contentClassName="overflow-hidden"
      actions={
        <div className="flex items-center gap-1">
        {/* A replay's alarm is the replay's: its start is found with the player, not in the live recording. */}
        {!replay && (
          <Button
            size="xs"
            variant="outline"
            title="The alarm's start at full rate: the window the views analysed then"
            onClick={() => setTime({ mode: 'past', at: detailsAt(alarm) })}
          >
            <HistoryIcon />
            Show details
          </Button>
        )}
        <Button
          size="icon-xs"
          variant="ghost"
          aria-label="Close alarm details"
          onClick={close}
        >
          <XIcon />
        </Button>
        </div>
      }
    >
      <div
        className={cn(
          'flex min-h-0 flex-col gap-3',
          !beside && 'h-full lg:flex-row',
        )}
      >
        <AlarmDetails
          alarm={alarm}
          // From the history: older than the list, so dated, and no longer acted on.
          recorded={!live}
          onAcknowledge={acknowledge}
          onSilence={silence}
          onAnnotate={annotate}
          variant="dashboard"
          className={cn('shrink-0 overflow-y-auto', !beside && 'lg:w-[340px]')}
        />
        {view ? view(alarm) : <AlarmView alarm={alarm} />}
      </div>
    </Panel>
  )
}
