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
import { ModeShapeDial } from './ModeShapeDial'
import { modeColor } from './modeColor'
import {
  type OscillationMode,
  useOscillationsSocket,
} from './useOscillationsSocket'

const LEVEL_CLASS: Record<OscillationMode['level'], string> = {
  Emergency: 'border-transparent bg-red-600/20 text-red-700 dark:text-red-400',
  Alert:
    'border-transparent bg-amber-500/20 text-amber-800 dark:text-amber-300',
  OK: 'border-transparent bg-muted text-muted-foreground',
}
const SEVERITY: Record<OscillationMode['level'], number> = {
  Emergency: 2,
  Alert: 1,
  OK: 0,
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

/** The mode worth looking at when nobody has picked one: the most severe,
 *  then the most excited, of the active modes. */
function mostRelevant(modes: OscillationMode[]): OscillationMode | undefined {
  return [...modes]
    .filter((m) => m.active)
    .sort(
      (a, b) =>
        SEVERITY[b.level] - SEVERITY[a.level] ||
        (b.excitation ?? 0) - (a.excitation ?? 0),
    )[0]
}

/**
 * The modes of the live grid: the `mode-bank` module's bank, over the `n4sid`
 * estimates it clusters.
 *
 * The map shows the estimates of the bank's horizon as a cloud of dots, and
 * each mode of the bank, in its own colour, at its median frequency and
 * damping: as damping against frequency, in the complex plane, or as frequency
 * against time with each estimate in the colour of its mode (focused, a picker
 * switches between them). The table gives each mode's values, its
 * excitation |z| (how much it oscillates now), and its alarm level: an excited
 * mode below the alert damping is an Alert, below the emergency damping an
 * Emergency. Focused, the mode shape of the selected mode is drawn beside the
 * map: which stations swing, and against which.
 *
 * An empty bank is the healthy case on a quiet grid: a mode is found only once
 * it has oscillated for a good part of the bank's horizon.
 */
export function OscillationsPanel({
  variant = 'dashboard',
}: {
  variant?: PanelVariant
}) {
  const { state, status, connected } = useOscillationsSocket()
  const [picked, setPicked] = useState<number | null>(null)
  const [view, setView] = useState<ModeMapView>('damping')
  const modes = state?.modes ?? []
  const ready = connected && state !== null
  const compact = variant === 'dashboard'
  const active = modes.filter((m) => m.active).length
  // The selected mode stays selected while the bank keeps it. Until someone
  // picks one, or once theirs is gone, the most relevant mode is picked for
  // them, and kept: re-ranking at every message would swap the mode shape
  // about as fast as the excitations change.
  const pinned = modes.find((m) => m.id === picked)
  const relevant = mostRelevant(modes)
  if (!pinned && relevant && relevant.id !== picked) setPicked(relevant.id)
  const selected = pinned ?? relevant ?? modes[0]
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
      focusHref="/oscillations"
      variant={variant}
      minBodyClass="min-h-[240px]"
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
          <div
            className={cn(
              'grid gap-2',
              !compact && selected && 'md:grid-cols-[3fr_2fr]',
            )}
          >
            <div className="flex flex-col gap-1">
              {!compact && (
                <Select
                  value={view}
                  onValueChange={(v) => setView(v as ModeMapView)}
                >
                  <SelectTrigger
                    size="sm"
                    className="ml-auto w-52"
                    aria-label="Map view"
                  >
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
              )}
              <ModeMap
                view={compact ? 'damping' : view}
                modes={modes}
                estimates={state.estimates}
                horizon={state.horizon}
                dampingAlert={state.damping_alert}
                dampingEmergency={state.damping_emergency}
                selectedId={compact ? null : (selected?.id ?? null)}
                onSelect={compact ? undefined : setPicked}
                height={compact ? 170 : 260}
              />
            </div>
            {!compact && selected && (
              <figure className="flex flex-col gap-1">
                <ModeShapeDial mode={selected} stations={state.stations} />
                <figcaption className="text-center text-xs text-muted-foreground">
                  Mode shape of mode {selected.id},{' '}
                  {selected.frequency_hz.toFixed(3)} Hz
                </figcaption>
              </figure>
            )}
          </div>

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
                  onClick={compact ? undefined : () => setPicked(m.id)}
                  data-state={
                    !compact && m.id === selected?.id ? 'selected' : undefined
                  }
                  className={cn(
                    !compact && 'cursor-pointer',
                    !m.active && 'text-muted-foreground',
                  )}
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
