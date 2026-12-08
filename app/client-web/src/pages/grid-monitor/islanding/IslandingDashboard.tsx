import { DashboardGrid } from '../DashboardGrid'
import { usePublishMapOverlay } from '../grid-view/mapOverlay'
import { PhasorsPanel } from '../phasors/PhasorsPanel'
import { AlarmDetailsDock } from './AlarmDetailsDock'
import { IslandsPanel } from './IslandsPanel'
import { useIslandingData } from './islandingContext'
import { useIslandColors } from './useIslandColors'
import { useIslandsOverlay } from './useIslandsOverlay'
import { useOpenAlarm } from './useOpenAlarm'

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
 * start and end marked, and the map flies to the islands that split off.
 */
export function IslandingDashboard() {
  return (
    <DashboardGrid>
      <IslandsOverlay />
      <AlarmDetailsDock className="col-span-full" />
      <IslandsPanel />
      <PhasorsByIsland />
    </DashboardGrid>
  )
}

/** Publishes the islands to the map. A component of its own, so that only it
 *  re-renders when the islanding socket ticks, not the dashboard's docks. */
function IslandsOverlay() {
  const { state } = useIslandingData()
  const { uuid } = useOpenAlarm()
  usePublishMapOverlay(useIslandsOverlay(state?.islanding?.islands, uuid))
  return null
}

/** The phasor dock, each phasor in its station's island colour: the islanding
 *  views are where those colours mean something. */
function PhasorsByIsland() {
  const { colorOf, colorKey } = useIslandColors()
  return (
    <PhasorsPanel
      variant="dashboard"
      colorOf={colorOf}
      colorKey={colorKey}
      subtitle="Bus voltage phasors across the grid, coloured by island"
    />
  )
}
