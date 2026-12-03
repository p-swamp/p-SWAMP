import { usePublishMapOverlay } from '../grid-view/mapOverlay'
import { PhasorsPanel } from '../phasors/PhasorsPanel'
import { AlarmDetailsDock } from './AlarmDetailsDock'
import { IslandsPanel } from './IslandsPanel'
import { useIslandingData } from './islandingContext'
import { useIslandsOverlay } from './useIslandsOverlay'

/**
 * The islanding dashboard (route `/islanding`), under the shell's map.
 *
 * It publishes the islands to the shared map as its overlay (`useIslandsOverlay`):
 * branches in their island's colours while the grid is split, a legend, and
 * each station's island on hover. Under the map it shows them as a table and the voltage phasors coloured the same way, so a
 * split shows as a group of phasors swinging away as well. All of it comes off
 * the shell's providers: the dashboard opens no socket.
 *
 * An islanding alarm opens here (`/islanding?alarm=<uuid>`): its details dock
 * on top, with every station's frequency coloured by island and the alarm's
 * start and end marked.
 */
export function IslandingDashboard() {
  return (
    <div className="grid min-w-0 gap-1.5 lg:grid-cols-2">
      <IslandsOverlay />
      <AlarmDetailsDock className="col-span-full" />
      <IslandsPanel />
      <PhasorsPanel variant="dashboard" />
    </div>
  )
}

/** Publishes the islands to the map. A component of its own, so that only it
 *  re-renders when the islanding socket ticks, not the dashboard's docks. */
function IslandsOverlay() {
  const { state } = useIslandingData()
  usePublishMapOverlay(useIslandsOverlay(state?.islanding?.islands))
  return null
}
