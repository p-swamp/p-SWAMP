import { useState } from 'react'

import { DashboardGrid } from '../DashboardGrid'
import { usePublishMapOverlay } from '../grid-view/mapOverlay'
import { AlarmDetailsDock } from '../islanding/AlarmDetailsDock'
import { GroupTracesPanel } from './GroupTracesPanel'
import { ModeShapePanel } from './ModeShapePanel'
import { OscillationsData } from './OscillationsData'
import { OscillationsPanel } from './OscillationsPanel'
import { useOscillationsData } from './oscillationsContext'
import { mostRelevant } from './relevance'
import { useCoherentGroups } from './useCoherentGroups'
import { useModeShapeOverlay } from './useModeShapeOverlay'

/**
 * The oscillation dashboard (route `/oscillations`), under or beside the
 * shell's map.
 *
 * One mode at a time: the mode table and map choose it, and the mode's shape
 * is drawn beside them. Its stations are split into coherent groups (up to
 * three, `useCoherentGroups`, with colours that hold still), and the map shows
 * the shape as an arrow per station in its group's colour
 * (`useModeShapeOverlay`) and the frequencies in those colours
 * (`GroupTracesPanel`, from the shell's measurement window). It mounts the oscillations socket itself
 * (`OscillationsData`), so the socket is open only while the dashboard shows.
 */
export function OscillationsDashboard() {
  return (
    <OscillationsData>
      <ModeDashboard />
    </OscillationsData>
  )
}

const EMPTY: string[] = []

function ModeDashboard() {
  const { state } = useOscillationsData()
  const modes = state?.modes ?? []
  const [picked, setPicked] = useState<number | null>(null)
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

  return (
    <DashboardGrid>
      <AlarmDetailsDock className="col-span-full" />
      <OscillationsPanel selected={selected} onSelect={setPicked} />
      <ModeShapePanel mode={selected} groups={groups} />
      <GroupTracesPanel groups={groups} />
    </DashboardGrid>
  )
}
