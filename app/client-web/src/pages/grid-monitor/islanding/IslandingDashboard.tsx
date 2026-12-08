import { PhasorsPanel } from '../phasors/PhasorsPanel'
import { AlarmDetailsDock } from './AlarmDetailsDock'
import { IslandsPanel } from './IslandsPanel'

/**
 * The islanding dashboard (route `/islanding`), under the shell's map.
 *
 * The map already shows the islands, coloured and lifted by frequency; this
 * adds them as a table and the voltage phasors coloured the same way, so a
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
      <AlarmDetailsDock className="col-span-full" />
      <IslandsPanel />
      <PhasorsPanel variant="dashboard" />
    </div>
  )
}
