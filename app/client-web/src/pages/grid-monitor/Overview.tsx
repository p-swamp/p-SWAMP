import { DashboardGrid } from './DashboardGrid'
import { AlarmDetailsDock } from './islanding/AlarmDetailsDock'
import { LineOutagePanel } from './line-outage/LineOutagePanel'
import { PhasorsPanel } from './phasors/PhasorsPanel'

/**
 * The monitor's normal mode (route `/`). With nothing open the shell shows the
 * map alone and this is not mounted. A module's dashboard is opened from its
 * row in the status dock, or from one of its alarms. An alarm whose module has
 * no dashboard yet opens here (`/?alarm=<uuid>`), as a details dock with the
 * frequencies alone, above the docks below.
 *
 * The phasor and line-outage docks are this client's additions; in Qt the
 * first is a layer and a separate window, and the second a layer only.
 */
export function Overview() {
  return (
    <DashboardGrid>
      <AlarmDetailsDock className="col-span-full" />
      <PhasorsPanel variant="dashboard" />
      <LineOutagePanel variant="dashboard" />
    </DashboardGrid>
  )
}
