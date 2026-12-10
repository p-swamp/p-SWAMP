import { useState } from 'react'
import { BellIcon, BellOffIcon, WifiOffIcon } from 'lucide-react'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'

import { Panel } from '../Panel'
import type { PanelVariant } from '../variant'
import { AlarmTable } from './AlarmTable'
import { useIslandingData } from './islandingContext'
import { useOpenAlarm } from './useOpenAlarm'

/**
 * The alarm overview — the Qt main window's "Alarms" dock.
 *
 * Reads the same socket as the grid view: alarms are derived from the
 * detector's status, and the server sends both together so a client cannot
 * render them inconsistently.
 *
 * The list is every module's, and the shell shows it on every dashboard.
 * Clicking a row opens the alarm on its module's dashboard (`useOpenAlarm`),
 * which shows its details; clicking the open alarm again closes it.
 *
 * Silenced alarms can be hidden (a toggle in the title bar, kept per
 * browser), but the open alarm is always listed, so its row stays selected.
 */
export function AlarmsPanel({
  variant = 'dashboard',
  fill,
  className,
}: {
  variant?: PanelVariant
  fill?: boolean
  className?: string
}) {
  const { state, status, connected, acknowledge, silence } = useIslandingData()
  const { uuid: selectedUuid, open, close } = useOpenAlarm()

  const [showSilenced, setShowSilenced] = useState(loadShowSilenced)
  const toggleSilenced = () => {
    setShowSilenced(!showSilenced)
    saveShowSilenced(!showSilenced)
  }

  const alarms = state?.alarms.alarms ?? []
  const silenced = alarms.filter((a) => a.status === 'silenced').length
  const listed = showSilenced
    ? alarms
    : alarms.filter((a) => a.status !== 'silenced' || a.uuid === selectedUuid)
  const unseen = alarms.filter((a) => a.status === 'unseen').length
  const ready = connected && state !== null

  return (
    <Panel
      title="Alarms"
      subtitle="Raised by the monitoring applications"
      status={status}
      ready={ready}
      variant={variant}
      fill={fill}
      className={className}
      minBodyClass="min-h-[160px]"
      contentClassName="p-0"
      actions={
        <Button
          size="xs"
          variant={showSilenced ? 'ghost' : 'secondary'}
          aria-pressed={!showSilenced}
          title={showSilenced ? 'Hide silenced alarms' : 'Show silenced alarms'}
          onClick={toggleSilenced}
        >
          <BellOffIcon />
          {showSilenced ? `Hide silenced (${silenced})` : `${silenced} silenced hidden`}
        </Button>
      }
      badge={
        connected ? (
          <Badge
            variant={unseen > 0 ? 'default' : 'secondary'}
            className={
              unseen > 0
                ? 'border-transparent bg-red-600/20 text-red-700 dark:text-red-400'
                : undefined
            }
          >
            <BellIcon className="size-3" />
            {unseen > 0 ? `${unseen} unseen` : `${alarms.length}`}
          </Badge>
        ) : (
          <Badge variant="outline" className="text-muted-foreground">
            <WifiOffIcon className="size-3" />
            Offline
          </Badge>
        )
      }
    >
      <AlarmTable
        alarms={listed}
        selectedUuid={selectedUuid}
        onSelect={(uuid) => {
          const alarm = uuid ? alarms.find((a) => a.uuid === uuid) : undefined
          if (alarm) open(alarm)
          else close()
        }}
        onAcknowledge={acknowledge}
        onSilence={silence}
        variant={variant}
      />
    </Panel>
  )
}

const STORAGE_KEY = 'pswamp.monitor.showSilencedAlarms'

function loadShowSilenced(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEY) !== 'off'
  } catch {
    return true
  }
}

function saveShowSilenced(shown: boolean): void {
  try {
    localStorage.setItem(STORAGE_KEY, shown ? 'on' : 'off')
  } catch {
    // Not kept; the choice still applies for this page.
  }
}
