import { useEffect, useState } from 'react'
import { useLocation, useNavigate, useOutlet } from 'react-router'
import { PanelBottomIcon, PanelRightIcon, XIcon } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

import {
  type DashboardPlacement,
  DashboardPlacementContext,
  loadPlacement,
  savePlacement,
} from './dashboardPlacement'
import { ALARM_PARAM, useShellHref } from './monitorTime'

import { MonitorTimeBar } from './MonitorTimeBar'
import { MonitorTimeData } from './MonitorTimeData'
import { AppStatusPanel } from './app-status/AppStatusPanel'
import { GridViewPanel } from './grid-view/GridViewPanel'
import { MapOverlayData } from './grid-view/MapOverlayData'
import { AlarmsPanel } from './islanding/AlarmsPanel'
import { IslandingData } from './islanding/IslandingData'
import { LineOutageData } from './line-outage/LineOutageData'
import { PhasorsData } from './phasors/PhasorsData'
import { PlayerBar } from './player/PlayerBar'
import { PlayerData } from './player/PlayerData'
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
 * same on every dashboard. The dashboard's own docks go under the map, or in a
 * column beside it (`DashboardPlacement`, a toggle in the grid view's title
 * bar, kept per browser). On Overview with no alarm open there are none, and
 * the map has the window; the close button beside that toggle goes there,
 * keeping the time.
 *
 * These are not loosely related pages: they are views of a *single* server-side
 * timeline. One simulation of the grid drives one measurement window and one
 * islanding detector, for every viewer, so every dock here is showing the same
 * instant — and the thing worth watching is a disturbance arriving in all of
 * them at once. Unless this browser replays a history (the player's bar, at the
 * top): then every dock shows this browser's replay instead, on the same
 * sockets, since the server picks the feed by client id.
 *
 * The shell opens six sockets, each at its own natural rate — the measurement
 * window at 10 Hz, phasors at 5 Hz, islanding and line outages on events,
 * status at 2 Hz, the player when it changes — so a slow or broken one degrades
 * alone. Five are opened by the providers below rather than by a panel, because
 * more than one view reads each: the grid view alone draws from four. A
 * provider re-renders only the views that read *it*, which is what keeps one
 * socket's tick from re-rendering the window. The islanding socket carries
 * every module's alarms, which is why the shell keeps it open on every
 * dashboard. A dashboard opens no socket itself: what it needs beyond these it
 * reads through a hook whose provider the dashboard mounts (the oscillation
 * dashboard's is a seventh).
 *
 * Above them all are the player (`PlayerData`), which holds this browser's run
 * on the server, and the time the monitor shows (`MonitorTimeData`): a replay
 * while the player is on a history, else the time in the URL, so that it
 * survives a move between dashboards: live, or a past instant (`MonitorTimeBar`
 * shows which, and moves it). The providers are where a time picks its source,
 * and each reads the past but the alarm list and the modules' statuses.
 *
 * The map draws the base grid plus the overlay the active dashboard publishes
 * (`MapOverlayData`, `usePublishMapOverlay`): island colours on `/islanding`,
 * nothing on Overview.
 */
export function MonitorShell() {
  const outlet = useOutlet()
  const { pathname, search } = useLocation()
  // Overview with nothing open leaves the window to the map: the dashboard's
  // docks appear when a dashboard or an alarm is.
  const showDashboard = pathname !== '/' || new URLSearchParams(search).has(ALARM_PARAM)
  const [placement, setPlacement] = useState<DashboardPlacement>(loadPlacement)
  useEffect(() => savePlacement(placement), [placement])

  return (
    <PlayerData>
      <MonitorTimeData>
        <MapOverlayData>
          <IslandingData>
            <LineOutageData>
              <PhasorsData>
                <TimeWindowData measurement="f">
                  {/* From `lg` up this is a window: it has the viewport's height and
                      everything scrolls inside its own dock. Below that there is no
                      room for a window, so the docks stack and the page scrolls. */}
                  <div className="flex w-full min-w-0 flex-1 flex-col gap-1.5 p-1.5 lg:min-h-0">
                    <MonitorTimeBar />

                    <div className="flex min-w-0 flex-1 flex-col gap-1.5 lg:min-h-0 lg:flex-row">
                      {/* The map, and the dashboard under or beside it. The
                          alarm list that opens an alarm stays where it was, in
                          view, with its selection showing. */}
                      <DashboardPlacementContext value={placement}>
                        <div className="flex min-w-0 flex-1 flex-col gap-1.5 lg:min-h-0">
                          <GridViewPanel
                            variant="dashboard"
                            toolbar={
                              showDashboard && (
                                <>
                                <PlacementToggle placement={placement} onChange={setPlacement} />
                                <CloseDashboard />
                              </>
                              )
                            }
                          />
                          {/* What the map shows, live or a replay, right under it. */}
                          <PlayerBar />
                          {showDashboard && placement === 'under' && (
                            // A share of the window's height, scrolling inside:
                            // the map keeps the rest.
                            <div className="flex min-w-0 shrink-0 flex-col gap-1.5 lg:h-2/5 lg:overflow-y-auto">
                              {outlet}
                            </div>
                          )}
                        </div>
                        {showDashboard && placement === 'beside' && (
                          <div className="flex min-w-0 shrink-0 flex-col gap-1.5 lg:w-[420px] lg:overflow-y-auto">
                            {outlet}
                          </div>
                        )}
                      </DashboardPlacementContext>

                      <aside className="flex shrink-0 flex-col gap-1.5 lg:w-[420px] lg:overflow-y-auto">
                        <FrequencyPanel variant="dashboard" />
                        <AppStatusPanel variant="dashboard" />
                        <AlarmsPanel
                          variant="dashboard"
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
        </MapOverlayData>
      </MonitorTimeData>
    </PlayerData>
  )
}

/** Back to the map alone: Overview, with no alarm open and the time kept. */
function CloseDashboard() {
  const navigate = useNavigate()
  const href = useShellHref()
  return (
    <Button
      size="icon-xs"
      variant="ghost"
      aria-label="Close the dashboard"
      title="Close the dashboard"
      onClick={() => navigate(href('/'))}
    >
      <XIcon />
    </Button>
  )
}

/** Under the map or beside it: the two placements of the dashboard's docks. */
function PlacementToggle({
  placement,
  onChange,
}: {
  placement: DashboardPlacement
  onChange: (placement: DashboardPlacement) => void
}) {
  const options = [
    { value: 'under', label: 'Dashboard under the map', Icon: PanelBottomIcon },
    { value: 'beside', label: 'Dashboard beside the map', Icon: PanelRightIcon },
  ] as const
  return (
    // Hidden below `lg`, where the docks stack whatever the choice.
    <div className="hidden overflow-hidden rounded-md border lg:flex">
      {options.map(({ value, label, Icon }) => (
        <button
          key={value}
          type="button"
          aria-label={label}
          title={label}
          aria-pressed={placement === value}
          onClick={() => onChange(value)}
          className={cn(
            'px-1.5 py-0.5 transition-colors',
            placement === value
              ? 'bg-primary text-primary-foreground'
              : 'bg-background text-muted-foreground hover:text-foreground',
          )}
        >
          <Icon className="size-3.5" />
        </button>
      ))}
    </div>
  )
}
