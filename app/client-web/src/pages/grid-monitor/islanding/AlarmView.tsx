import { useCallback, useMemo } from 'react'
import { HistoryIcon, LayersIcon } from 'lucide-react'

import { Button } from '@/components/ui/button'

import { useMonitorTime, useSetMonitorTime } from '../monitorTime'
import { TRACE_COLOR } from '../palette'
import { TimeWindowChart } from '../time-window/TimeWindowChart'
import { alarmMarkers } from '../time-window/alarmWindow'
import { useAlarmBackdrop } from '../time-window/useAlarmBackdrop'
import { alarmWindowNote, useAlarmWindow } from '../time-window/useAlarmWindow'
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
 * Live, the traces run from a minute before the alarm to now, and grow while
 * it lasts (`useAlarmWindow`): what the live window no longer holds read from
 * the recording, thinned, the rest live. "Show the alarm's start" moves the
 * shell's time to it instead, for the detail: the thirty seconds around a
 * playhead, at full rate, stepped and slid from the shell's time bar. There,
 * "Whole alarm" draws the alarm's whole span in grey behind that window
 * (`useAlarmBackdrop`), so it shows where in the event the window sits. On a
 * replay the alarm is the replay's, in the history's time, so the chart is the
 * replay's window and the button is left out: the player finds its start.
 */
export function AlarmView({ alarm }: { alarm: Alarm }) {
  const { buffer, subscribe, channels, recorded } = useAlarmWindow(alarm)
  const time = useMonitorTime()
  const setTime = useSetMonitorTime()
  const { colorOf } = useIslandColors()
  const byIsland = alarm.dashboard === 'islanding'

  const strokeOf = useCallback(
    (channel: ChannelInfo) => (byIsland ? colorOf(channel.station) : TRACE_COLOR),
    [byIsland, colorOf],
  )
  const markers = useMemo(
    () => alarmMarkers({ t_start: alarm.t_start, t_end: alarm.t_end }),
    [alarm.t_start, alarm.t_end],
  )
  const note = alarmWindowNote(recorded)
  const backdrop = useAlarmBackdrop(alarm)

  return (
    <div className="min-w-0 flex-1">
      <div className="flex items-center justify-between gap-2 pb-1">
        <span className="text-[11px] text-muted-foreground">{note}</span>
        <div className="flex items-center gap-1">
          {backdrop.available && (
            <WholeAlarmToggle shown={backdrop.shown} onChange={backdrop.setShown} />
          )}
          {/* A replay's alarm is the replay's: its start is found with the player, not in the live recording. */}
          {time.mode !== 'replay' && (
            <Button
              size="xs"
              variant="outline"
              onClick={() => setTime({ mode: 'past', at: alarm.t_start + AFTER_START })}
            >
              <HistoryIcon />
              Show the alarm's start
            </Button>
          )}
        </div>
      </div>
      <TimeWindowChart
        buffer={buffer}
        subscribe={subscribe}
        channels={channels}
        height={CHART_HEIGHT}
        legend={false}
        strokeOf={strokeOf}
        markers={markers}
        yLabel="f [Hz]"
        backdrop={backdrop.rows}
      />
    </div>
  )
}

/** Whether the alarm's whole span is drawn in grey behind the analysed window. */
export function WholeAlarmToggle({
  shown,
  onChange,
}: {
  shown: boolean
  onChange: (shown: boolean) => void
}) {
  return (
    <Button
      size="xs"
      variant={shown ? 'default' : 'outline'}
      aria-pressed={shown}
      title="Draw the alarm's whole span in grey behind the window analysed at this time"
      onClick={() => onChange(!shown)}
    >
      <LayersIcon />
      Whole alarm
    </Button>
  )
}
