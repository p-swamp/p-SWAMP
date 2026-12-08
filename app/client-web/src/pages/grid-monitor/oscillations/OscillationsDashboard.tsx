import { useMemo, useState } from 'react'

import { Button } from '@/components/ui/button'

import { DashboardGrid } from '../DashboardGrid'
import { usePublishMapOverlay } from '../grid-view/mapOverlay'
import { AlarmDetailsDock } from '../islanding/AlarmDetailsDock'
import { useIslandingData } from '../islanding/islandingContext'
import type { Alarm } from '../islanding/useIslandingSocket'
import { useOpenAlarm } from '../islanding/useOpenAlarm'
import { GroupTracesPanel } from './GroupTracesPanel'
import { ModeShapePanel } from './ModeShapePanel'
import { OscillationsData } from './OscillationsData'
import { OscillationsPanel } from './OscillationsPanel'
import { useOscillationsData } from './oscillationsContext'
import { mostRelevant } from './relevance'
import { useCoherentGroups } from './useCoherentGroups'
import { useModeShapeOverlay } from './useModeShapeOverlay'
import type { OscillationMode } from './useOscillationsSocket'

/**
 * The oscillation dashboard (route `/oscillations`), under or beside the
 * shell's map.
 *
 * One mode at a time: the mode table and map choose it, and the mode's shape
 * is drawn beside them. Its stations are split into coherent groups (up to
 * three, `useCoherentGroups`, with colours that hold still). The map shows the
 * shape as an arrow per station in its group's colour (`useModeShapeOverlay`),
 * and a dock the frequencies in those colours (`GroupTracesPanel`, from the
 * shell's measurement window).
 *
 * An oscillation alarm opens here (`/oscillations?alarm=<uuid>`): the mode it
 * names (`alarm.subject.mode_id`) is selected, its details dock is shown on
 * top, and its start and end are marked on the traces. If that mode has left
 * the bank (dormant too long), the dock says so and the most relevant mode is
 * shown instead.
 *
 * It mounts the oscillations socket itself (`OscillationsData`), so the
 * socket is open only while the dashboard shows.
 */
export function OscillationsDashboard() {
  return (
    <OscillationsData>
      <ModeDashboard />
    </OscillationsData>
  )
}

const EMPTY: string[] = []

/** The mode an alarm is about, if it names one (the mode bank's `subject`). */
function modeIdOf(alarm: Alarm | undefined): number | null {
  const id = alarm?.subject?.mode_id
  return typeof id === 'number' ? id : null
}

function ModeDashboard() {
  const { state } = useOscillationsData()
  const modes = state?.modes ?? []
  const [picked, setPicked] = useState<number | null>(null)

  // An alarm opened here selects the mode it names, once: the user can pick
  // another while it is open.
  const { uuid } = useOpenAlarm()
  const { state: islanding } = useIslandingData()
  const alarm = uuid ? islanding?.alarms.alarms.find((a) => a.uuid === uuid) : undefined
  const alarmMode = modeIdOf(alarm)
  const [seenAlarm, setSeenAlarm] = useState<string | null>(null)
  if (alarm && alarm.uuid !== seenAlarm) {
    setSeenAlarm(alarm.uuid)
    if (alarmMode !== null) setPicked(alarmMode)
  }
  // The selected mode stays selected while the bank keeps it. Until someone
  // picks one, or once theirs is gone, the most relevant mode is picked for
  // them, and kept: re-ranking at every message would swap the mode shape
  // about as fast as the excitations change.
  const pinned = modes.find((m) => m.id === picked)
  const relevant = mostRelevant(modes)
  if (!pinned && relevant && relevant.id !== picked) setPicked(relevant.id)
  const selected = pinned ?? relevant ?? modes[0]
  const stations = state?.stations ?? EMPTY
  const groups = useCoherentGroups(selected, stations)
  usePublishMapOverlay(useModeShapeOverlay(selected, stations, groups))
  const markers = useMemo(
    () =>
      alarm
        ? [
            { t: alarm.t_start, label: 'Alarm start' },
            ...(alarm.t_end !== null ? [{ t: alarm.t_end, label: 'Alarm end' }] : []),
          ]
        : undefined,
    [alarm],
  )

  return (
    <DashboardGrid>
      <AlarmDetailsDock
        className="col-span-full"
        view={(open) => (
          <AlarmMode
            modeId={modeIdOf(open)}
            modes={modes}
            selected={selected}
            onSelect={setPicked}
          />
        )}
      />
      <OscillationsPanel selected={selected} onSelect={setPicked} />
      <ModeShapePanel mode={selected} groups={groups} />
      <GroupTracesPanel groups={groups} markers={markers} />
    </DashboardGrid>
  )
}

/**
 * The right-hand side of an oscillation alarm's details: which mode it is
 * about, and whether that is the one the dashboard shows. The data itself is
 * in the dashboard's own docks, below.
 */
function AlarmMode({
  modeId,
  modes,
  selected,
  onSelect,
}: {
  modeId: number | null
  modes: OscillationMode[]
  selected: OscillationMode | undefined
  onSelect: (id: number) => void
}) {
  const mode = modes.find((m) => m.id === modeId)
  return (
    <div className="flex min-w-0 flex-1 flex-col gap-2 text-sm">
      {modeId === null ? (
        <p>This alarm names no mode. The dashboard shows the most relevant one.</p>
      ) : !mode ? (
        <p role="status">
          Mode {modeId} has left the bank: it went unseen for too long.
          {selected && ` Mode ${selected.id} is shown instead, the most relevant now.`}
        </p>
      ) : (
        <>
          <p>
            About mode {mode.id}, {mode.frequency_hz.toFixed(3)} Hz
            {mode.damping != null && `, damping ${(mode.damping * 100).toFixed(1)} %`}.
            {selected?.id === mode.id
              ? ' Its shape, groups and traces are below, with the alarm marked.'
              : ''}
          </p>
          {selected?.id !== mode.id && (
            <Button size="xs" variant="outline" className="self-start" onClick={() => onSelect(mode.id)}>
              Show mode {mode.id}
            </Button>
          )}
        </>
      )}
    </div>
  )
}
