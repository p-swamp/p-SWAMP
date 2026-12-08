import { useCallback } from 'react'

import { Panel } from '../Panel'
import { TRACE_COLOR } from '../palette'
import { TimeWindowChart, type TimeMarker } from '../time-window/TimeWindowChart'
import { useTimeWindowData } from '../time-window/timeWindowContext'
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
 * station's frequency: no socket of its own. An open alarm's start and end
 * are marked (`markers`).
 */
export function GroupTracesPanel({
  groups,
  markers,
}: {
  groups: StableGroups | null
  markers?: TimeMarker[]
}) {
  const { buffer, subscribe, channels, status, ready } = useTimeWindowData()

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
      footer="Bright: each group's representative. Faint: the other stations of the group."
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
      />
    </Panel>
  )
}
