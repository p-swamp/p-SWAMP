import { useState } from 'react'
import { BellIcon, BellOffIcon, HistoryIcon, WifiOffIcon } from 'lucide-react'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'

import { LOCAL_DATED_CLOCK } from '../clock'
import { useMonitorTime } from '../monitorTime'
import { Panel } from '../Panel'
import type { PanelVariant } from '../variant'
import { AlarmTable } from './AlarmTable'
import type { AlarmHistory } from './useAlarmHistory'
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
 *
 * History (the other toggle) lists the live grid's recorded alarms instead,
 * the last week's and further back on asking (`useAlarmHistory`), dated, and
 * with no actions on the rows: the list's alarms are the ones acted on. A row
 * opens its alarm as the list's do, read only. Not on a replay, whose alarms
 * are its own.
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
  const { state, status, connected, acknowledge, silence, history } = useIslandingData()
  const { uuid: selectedUuid, open, close } = useOpenAlarm()
  const replay = useMonitorTime().mode === 'replay'
  const [historyShown, setHistoryShown] = useState(false)
  const showingHistory = historyShown && !replay
  const toggleHistory = () => {
    if (!historyShown) history.read()
    setHistoryShown(!historyShown)
  }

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
      subtitle={
        showingHistory
          ? 'Recorded alarms of the live grid, older than the list'
          : 'Raised by the monitoring applications'
      }
      status={status}
      ready={ready}
      variant={variant}
      fill={fill}
      className={className}
      minBodyClass="min-h-[160px]"
      contentClassName="p-0"
      actions={
        <div className="flex items-center gap-1">
          {!showingHistory && (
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
          )}
          {!replay && (
            <Button
              size="xs"
              variant={historyShown ? 'secondary' : 'ghost'}
              aria-pressed={historyShown}
              title={historyShown ? 'Back to the alarm list' : 'The recorded alarms, older than the list'}
              onClick={toggleHistory}
            >
              <HistoryIcon />
              History
            </Button>
          )}
        </div>
      }
      footer={showingHistory ? <HistoryFooter history={history} /> : undefined}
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
      {showingHistory ? (
        <AlarmTable
          alarms={history.alarms}
          selectedUuid={selectedUuid}
          onSelect={(uuid) => {
            const alarm = uuid ? history.alarms.find((a) => a.uuid === uuid) : undefined
            if (alarm) open(alarm)
            else close()
          }}
          onAcknowledge={acknowledge}
          onSilence={silence}
          variant={variant}
          clock={LOCAL_DATED_CLOCK}
          readOnly
          empty={HISTORY_EMPTY[history.status]}
        />
      ) : (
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
      )}
    </Panel>
  )
}

/** What the history's table says when it lists nothing. */
const HISTORY_EMPTY: Record<AlarmHistory['status'], string> = {
  idle: 'Reading the alarm history…',
  reading: 'Reading the alarm history…',
  ready: 'No alarms recorded in this span.',
  none: 'The server records no alarms.',
  error: 'The alarm history could not be read.',
}

/** How far back the history reaches, and the way further back. */
function HistoryFooter({ history }: { history: AlarmHistory }) {
  return (
    <div className="flex items-center justify-between gap-2">
      <span>
        {history.since === null
          ? ''
          : `Since ${LOCAL_DATED_CLOCK.at(history.since).slice(0, 10)} · ${history.alarms.length} alarms`}
        {history.status === 'reading' && history.alarms.length > 0 ? ' · reading…' : ''}
      </span>
      <Button
        size="xs"
        variant="outline"
        disabled={history.status === 'reading' || history.status === 'none'}
        onClick={history.older}
      >
        A week older
      </Button>
    </div>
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
