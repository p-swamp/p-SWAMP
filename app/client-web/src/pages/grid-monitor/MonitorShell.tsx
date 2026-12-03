import { useState } from 'react'
import { Outlet } from 'react-router'

import { MonitorTimeData } from './MonitorTimeData'
import { PortCaveat } from './PortCaveat'
import { AppStatusPanel } from './app-status/AppStatusPanel'
import { GridViewPanel } from './grid-view/GridViewPanel'
import { AlarmDetailsDock } from './islanding/AlarmDetailsDock'
import { AlarmsPanel } from './islanding/AlarmsPanel'
import { IslandingData } from './islanding/IslandingData'
import { LineOutageData } from './line-outage/LineOutageData'
import { PhasorsData } from './phasors/PhasorsData'
import { FrequencyPanel } from './time-window/FrequencyPanel'
import { TimeWindowData } from './time-window/TimeWindowData'

/**
 * The grid monitor's main window: one map, and the active dashboard beside it.
 *
 * A layout route (see App.tsx). The index route renders `Overview` in its
 * outlet and each module's dashboard renders there at `/<slug>`, so moving
 * between them keeps this component mounted: the WebGL canvas, the camera, the
 * loaded topology and the shared sockets all stay as they were, and only the
 * part under the map changes.
 *
 * Laid out as the Qt main window is (`gui/main_window.py`): the grid view is
 * the central widget and takes whatever room there is, and a column of docks
 * runs down its right — frequency, status, alarms. Those are the shell's, the
 * same on every dashboard. The dashboard's own docks go under the map.
 *
 * These are not loosely related pages: they are views of a *single* server-side
 * timeline. One simulation of the grid drives one measurement window and one
 * islanding detector, for every viewer, so every dock here is showing the same
 * instant — and the thing worth watching is a disturbance arriving in all of
 * them at once.
 *
 * The shell opens five sockets, each at its own natural rate — the measurement
 * window at 10 Hz, phasors at 5 Hz, islanding and line outages on events,
 * status at 2 Hz — so a slow or broken one degrades alone. Four are opened by
 * the providers below rather than by a panel, because more than one view reads
 * each: the grid view alone draws from four. A provider re-renders only the
 * views that read *it*, which is what keeps one socket's tick from re-rendering
 * the window. The islanding socket carries every module's alarms, which is why
 * the shell keeps it open on every dashboard. A dashboard opens no socket
 * itself: what it needs beyond these it reads through a hook whose provider the
 * dashboard mounts (Overview's oscillations dock is the sixth socket on `/`).
 *
 * Above them all is the time the monitor shows (`MonitorTimeData`), read from
 * the URL so that it survives a move between dashboards. Only live exists so
 * far; the providers are where another time would pick another source.
 */
export function MonitorShell() {
  const [alarmUuid, setAlarmUuid] = useState<string | null>(null)

  return (
    <MonitorTimeData>
      <IslandingData>
        <LineOutageData>
          <PhasorsData>
            <TimeWindowData measurement="f">
              {/* From `lg` up this is a window: it has the viewport's height and
                  everything scrolls inside its own dock. Below that there is no
                  room for a window, so the docks stack and the page scrolls. */}
              <div className="flex w-full min-w-0 flex-1 flex-col gap-1.5 p-1.5 lg:min-h-0">
                <PortCaveat />

                <div className="flex min-w-0 flex-1 flex-col gap-1.5 lg:min-h-0 lg:flex-row">
                  {/* The map, and the dashboard under it. The alarm list that
                      opens an alarm stays where it was, in view, with its
                      selection showing. */}
                  <div className="flex min-w-0 flex-1 flex-col gap-1.5 lg:min-h-0">
                    <GridViewPanel variant="dashboard" />
                    {alarmUuid && (
                      <AlarmDetailsDock
                        uuid={alarmUuid}
                        onClose={() => setAlarmUuid(null)}
                      />
                    )}
                    {/* A share of the window's height, scrolling inside: the
                        map keeps the rest. */}
                    <div className="flex min-w-0 shrink-0 flex-col gap-1.5 lg:h-2/5 lg:overflow-y-auto">
                      <Outlet />
                    </div>
                  </div>

                  <aside className="flex shrink-0 flex-col gap-1.5 lg:w-[420px] lg:overflow-y-auto">
                    <FrequencyPanel variant="dashboard" />
                    <AppStatusPanel variant="dashboard" />
                    <AlarmsPanel
                      variant="dashboard"
                      selectedUuid={alarmUuid}
                      onSelect={setAlarmUuid}
                      fill
                      className="min-h-[124px]"
                    />
                  </aside>
                </div>
              </div>
            </TimeWindowData>
          </PhasorsData>
        </LineOutageData>
      </IslandingData>
    </MonitorTimeData>
  )
}
