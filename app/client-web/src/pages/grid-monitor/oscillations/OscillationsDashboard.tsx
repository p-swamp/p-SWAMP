import { useState } from 'react'

import { DashboardGrid } from '../DashboardGrid'
import { AlarmDetailsDock } from '../islanding/AlarmDetailsDock'
import { ModeShapePanel } from './ModeShapePanel'
import { OscillationsData } from './OscillationsData'
import { OscillationsPanel } from './OscillationsPanel'
import { useOscillationsData } from './oscillationsContext'
import { mostRelevant } from './relevance'

/**
 * The oscillation dashboard (route `/oscillations`), under or beside the
 * shell's map.
 *
 * One mode at a time: the mode table and map choose it, and the mode's shape
 * is drawn beside them. It mounts the oscillations socket itself
 * (`OscillationsData`), so the socket is open only while the dashboard shows.
 */
export function OscillationsDashboard() {
  return (
    <OscillationsData>
      <ModeDashboard />
    </OscillationsData>
  )
}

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

  return (
    <DashboardGrid>
      <AlarmDetailsDock className="col-span-full" />
      <OscillationsPanel selected={selected} onSelect={setPicked} />
      <ModeShapePanel mode={selected} />
    </DashboardGrid>
  )
}
