import { useCallback, useMemo } from 'react'

import { Panel } from '../Panel'
import { TRACE_COLOR } from '../palette'
import { WholeAlarmToggle } from '../islanding/AlarmView'
import type { Alarm } from '../islanding/useIslandingSocket'
import { alarmMarkers } from '../time-window/alarmWindow'
import { TimeWindowChart } from '../time-window/TimeWindowChart'
import { useTimeWindowData } from '../time-window/timeWindowContext'
import { useAlarmBackdrop } from '../time-window/useAlarmBackdrop'
import { alarmWindowNote, useAlarmWindow } from '../time-window/useAlarmWindow'
import type { ChannelInfo } from '../time-window/useTimeWindowSocket'
import type { StableGroups } from './stableGroups'

// A constant: the height is a dependency of the effect that builds the plot.
const CHART_HEIGHT = 200

/** Hex alpha for the stations that are not a group's representative: the
 *  group's colour still reads, and the representatives stand out over it. */
const MEMBER_ALPHA = '66'
/** A station in no group (never estimated in this mode): barely there. */
const UNGROUPED = `${TRACE_COLOR}33`

/**
 * Every station's frequency, coloured by its coherent group in the selected
 * mode: each group's representative bright, the rest of the group faint, so
 * the areas swinging against each other show as bands moving in opposition.
 *
 * The traces are the shell's measurement window (`useTimeWindowData`), every
 * station's frequency: no socket of its own. With an alarm open, live, they
 * run from a minute before it to now (`useAlarmWindow`), its start and end marked;
 * at a past time, "Whole alarm" draws its whole span in grey behind the
 * window (`useAlarmBackdrop`).
 */
export function GroupTracesPanel({
  groups,
  alarm,
}: {
  groups: StableGroups | null
  alarm?: Alarm
}) {
  const { status, ready } = useTimeWindowData()
  const { buffer, subscribe, channels, recorded } = useAlarmWindow(alarm ?? null)
  const markers = useMemo(() => (alarm ? alarmMarkers(alarm) : undefined), [alarm])
  const backdrop = useAlarmBackdrop(alarm ?? null)

  const strokeOf = useCallback(
    (channel: ChannelInfo) => {
      const station = channel.station.trim()
      const group = groups?.groupOf.get(station)
      if (!groups || group === undefined) return UNGROUPED
      const color = groups.colors[group]
      return groups.representatives[group] === station ? color : color + MEMBER_ALPHA
    },
    [groups],
  )

  return (
    <Panel
      title="Frequency by coherent group"
      status={status}
      ready={ready}
      className="col-span-full"
      minBodyClass="min-h-[200px]"
      actions={
        backdrop.available && (
          <WholeAlarmToggle shown={backdrop.shown} onChange={backdrop.setShown} />
        )
      }
      footer={[
        "Bright: each group's representative. Faint: the other stations of the group.",
        alarmWindowNote(recorded),
      ]
        .filter(Boolean)
        .join(' ')}
    >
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
    </Panel>
  )
}
