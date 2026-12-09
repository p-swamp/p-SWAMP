import { useCallback, useMemo } from 'react'
import { HistoryIcon } from 'lucide-react'

import { Button } from '@/components/ui/button'

import { useSetMonitorTime } from '../monitorTime'
import { TRACE_COLOR } from '../palette'
import { TimeWindowChart } from '../time-window/TimeWindowChart'
import { useTimeWindowData } from '../time-window/timeWindowContext'
import type { ChannelInfo } from '../time-window/useTimeWindowSocket'
import { useIslandColors } from './useIslandColors'
import type { Alarm } from './useIslandingSocket'

// A constant: the height is a dependency of the effect that builds the plot.
const CHART_HEIGHT = 208
/** Seconds of the window after the alarm's start, when it is shown: the rest is before it. */
const AFTER_START = 20

/**
 * The view that goes with an alarm — the right-hand side of the Qt
 * `AlarmHandlingDialogue`, chosen there by which application raised it, and
 * here by the dashboard the alarm belongs to (`alarm.dashboard`).
 *
 * For an islanding alarm that is `IslandingAlarmView`'s traces: every
 * station's frequency, coloured by the island it is in, so the split shows as
 * a band of traces parting. The rest of that view is the dashboard the alarm
 * opens on: the phasors coloured the same way are its phasor dock, and the
 * islands' names are the map's legend. Any other alarm gets what Qt's default
 * view gives it, the frequencies alone.
 *
 * The alarm's start and end are marked on the time axis, as there.
 *
 * On the live grid, an alarm raised more than thirty seconds ago has scrolled out of the
 * window, so "Show the alarm's start" moves the shell's time to it: the window
 * is then read from the recording, and stepped from the shell's time bar. That
 * is Qt's time slider, as a playhead every view shares; a slider over the
 * alarm's whole span is still to come.
 */
export function AlarmView({ alarm }: { alarm: Alarm }) {
  const { buffer, subscribe, channels, time } = useTimeWindowData()
  const setTime = useSetMonitorTime()
  const { colorOf } = useIslandColors()
  const byIsland = alarm.dashboard === 'islanding'

  const strokeOf = useCallback(
    (channel: ChannelInfo) => (byIsland ? colorOf(channel.station) : TRACE_COLOR),
    [byIsland, colorOf],
  )
  const markers = useMemo(
    () => [
      { t: alarm.t_start, label: 'Alarm start' },
      ...(alarm.t_end !== null ? [{ t: alarm.t_end, label: 'Alarm end' }] : []),
    ],
    [alarm.t_start, alarm.t_end],
  )

  return (
    <div className="min-w-0 flex-1">
      {/* A replay's alarm is the replay's: its start is found with the player, not in the live recording. */}
      {time.mode !== 'replay' && (
        <div className="flex justify-end pb-1">
          <Button
            size="xs"
            variant="outline"
            onClick={() => setTime({ mode: 'past', at: alarm.t_start + AFTER_START })}
          >
            <HistoryIcon />
            Show the alarm's start
          </Button>
        </div>
      )}
      <TimeWindowChart
        buffer={buffer}
        subscribe={subscribe}
        channels={channels}
        height={CHART_HEIGHT}
        legend={false}
        strokeOf={strokeOf}
        markers={markers}
        yLabel="f [Hz]"
      />
    </div>
  )
}
