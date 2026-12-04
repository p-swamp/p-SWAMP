import { AlarmDetailsDock } from './islanding/AlarmDetailsDock'
import { LineOutagePanel } from './line-outage/LineOutagePanel'
import { OscillationsPanel } from './oscillations/OscillationsPanel'
import { PhasorsPanel } from './phasors/PhasorsPanel'

/**
 * The monitor's normal mode (route `/`): what the shell shows under the map
 * when no dashboard is open. A module's dashboard is opened from its row in
 * the status dock, or from one of its alarms. An alarm whose module has no
 * dashboard yet opens here, as a details dock with the frequencies alone.
 *
 * The phasor and line-outage docks are this client's additions; in Qt the
 * first is a layer and a separate window, and the second a layer only. The
 * oscillations dock (the mode bank) is new here, and opens its own socket
 * while Overview is showing.
 */
export function Overview() {
  return (
    <div className="grid min-w-0 gap-1.5 lg:grid-cols-2 xl:grid-cols-3">
      <AlarmDetailsDock className="col-span-full" />
      <PhasorsPanel variant="dashboard" />
      <LineOutagePanel variant="dashboard" />
      <OscillationsPanel variant="dashboard" />
    </div>
  )
}
