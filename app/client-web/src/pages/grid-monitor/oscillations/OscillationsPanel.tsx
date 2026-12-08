import { useState } from 'react'
import { ActivityIcon, WifiOffIcon } from 'lucide-react'

import { Badge } from '@/components/ui/badge'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { cn } from '@/lib/utils'

import { Panel } from '../Panel'
import { type PanelVariant, tableDensity } from '../variant'
import { ModeMap } from './ModeMap'
import { MODE_MAP_VIEWS, type ModeMapView } from './modeMapView'
import { modeColor } from './modeColor'
import { useOscillationsData } from './oscillationsContext'
import type { OscillationMode } from './useOscillationsSocket'

const LEVEL_CLASS: Record<OscillationMode['level'], string> = {
  Emergency: 'border-transparent bg-red-600/20 text-red-700 dark:text-red-400',
  Alert:
    'border-transparent bg-amber-500/20 text-amber-800 dark:text-amber-300',
  OK: 'border-transparent bg-muted text-muted-foreground',
}

function clockTime(epochSeconds: number): string {
  return new Date(epochSeconds * 1000).toLocaleTimeString(undefined, {
    hour12: false,
  })
}

function percent(ratio: number | null): string {
  return ratio == null ? '–' : `${(ratio * 100).toFixed(1)} %`
}

function millihertz(hz: number | null): string {
  return hz == null ? '–' : (hz * 1000).toFixed(1)
}

/**
 * The modes of the live grid: the `mode-bank` module's bank, over the `n4sid`
 * estimates it clusters.
 *
 * The map shows the estimates of the bank's horizon as a cloud of dots, and
 * each mode of the bank, in its own colour, at its median frequency and
 * damping: as damping against frequency, in the complex plane, or as frequency
 * against time with each estimate in the colour of its mode (a picker switches
 * between them). The table gives each mode's values, its excitation |z| (how
 * much it oscillates now), and its alarm level: an excited mode below the
 * alert damping is an Alert, below the emergency damping an Emergency.
 *
 * One mode is selected, by the oscillation dashboard (`selected`): clicking a
 * row or a mode on the map asks for another (`onSelect`). The dashboard draws
 * the selected mode's shape, groups and traces beside it.
 *
 * An empty bank is the healthy case on a quiet grid: a mode is found only once
 * it has oscillated for a good part of the bank's horizon.
 */
export function OscillationsPanel({
  variant = 'dashboard',
  selected,
  onSelect,
}: {
  variant?: PanelVariant
  /** The mode the dashboard shows. */
  selected: OscillationMode | undefined
  onSelect: (id: number) => void
}) {
  const { state, status, connected } = useOscillationsData()
  const [view, setView] = useState<ModeMapView>('damping')
  const modes = state?.modes ?? []
  const ready = connected && state !== null
  const compact = variant === 'dashboard'
  const active = modes.filter((m) => m.active).length
  const nEstimates = state?.estimates.t.length ?? 0

  const levelVariant =
    state?.status === 'Emergency'
      ? 'destructive'
      : state?.status === 'Alert'
        ? 'outline'
        : 'secondary'

  return (
    <Panel
      title="Oscillations"
      subtitle="Electromechanical modes from N4SID, clustered into a mode bank, with their excitation and alarms"
      status={status}
      ready={ready}
      focusedClassName="w-full max-w-5xl"
      variant={variant}
      minBodyClass="min-h-[240px]"
      actions={
        <Select value={view} onValueChange={(v) => setView(v as ModeMapView)}>
          <SelectTrigger size="sm" className="h-6 w-44 text-xs" aria-label="Map view">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {MODE_MAP_VIEWS.map((v) => (
              <SelectItem key={v.value} value={v.value}>
                {v.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      }
      badge={
        connected ? (
          <Badge variant={levelVariant}>
            <ActivityIcon className="size-3" />
            {active === 1 ? '1 mode' : `${active} modes`}
          </Badge>
        ) : (
          <Badge variant="outline" className="text-muted-foreground">
            <WifiOffIcon className="size-3" />
            Offline
          </Badge>
        )
      }
      footer={
        state
          ? `${state.app_name ?? 'mode-bank'} · ${state.horizon.toFixed(0)} s horizon` +
            (state.window_length
              ? ` · N4SID ${state.window_length.toFixed(0)} s windows`
              : '') +
            ` · ${nEstimates} estimates`
          : undefined
      }
    >
      {state && (
        <div className="flex flex-col gap-2">
          <ModeMap
            view={view}
            modes={modes}
            estimates={state.estimates}
            horizon={state.horizon}
            dampingAlert={state.damping_alert}
            dampingEmergency={state.damping_emergency}
            selectedId={selected?.id ?? null}
            onSelect={onSelect}
            height={compact ? 190 : 260}
          />

          <Table className={tableDensity(variant)}>
            <TableHeader>
              <TableRow>
                <TableHead>Mode</TableHead>
                <TableHead className="text-right">Freq. [Hz]</TableHead>
                <TableHead className="text-right">Damping</TableHead>
                <TableHead className="text-right">|z| [mHz]</TableHead>
                {!compact && <TableHead>State</TableHead>}
                {!compact && <TableHead>Last seen</TableHead>}
                <TableHead>Level</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {modes.map((m) => (
                <TableRow
                  key={m.id}
                  onClick={() => onSelect(m.id)}
                  data-state={m.id === selected?.id ? 'selected' : undefined}
                  aria-selected={m.id === selected?.id}
                  className={cn('cursor-pointer', !m.active && 'text-muted-foreground')}
                >
                  <TableCell>
                    <span className="inline-flex items-center gap-1.5 tabular-nums">
                      <span
                        aria-hidden
                        className="inline-block size-2.5 rounded-full"
                        style={{ background: modeColor(m.id) }}
                      />
                      {m.id}
                      {compact && m.tentative && (
                        <span className="text-muted-foreground">?</span>
                      )}
                    </span>
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {m.frequency_hz.toFixed(3)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {percent(m.damping)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {millihertz(m.excitation)}
                  </TableCell>
                  {!compact && (
                    <TableCell>
                      {!m.active
                        ? 'Dormant'
                        : m.tentative
                          ? 'Tentative'
                          : 'Active'}
                    </TableCell>
                  )}
                  {!compact && (
                    <TableCell className="tabular-nums">
                      {clockTime(m.last_seen)}
                    </TableCell>
                  )}
                  <TableCell>
                    <Badge className={LEVEL_CLASS[m.level]}>{m.level}</Badge>
                  </TableCell>
                </TableRow>
              ))}
              {modes.length === 0 && (
                <TableRow>
                  <TableCell
                    colSpan={compact ? 5 : 7}
                    className="h-12 text-center whitespace-normal text-muted-foreground"
                  >
                    No modes in the bank: nothing has oscillated for long enough
                    to be found.
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </div>
      )}
    </Panel>
  )
}
