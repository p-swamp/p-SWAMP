import { Button } from '@/components/ui/button'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { cn } from '@/lib/utils'

import type { Clock } from '../clock'
import { useClock } from '../monitorTime'
import { type PanelVariant, tableDensity } from '../variant'
import type { Alarm, AlarmStatus } from './useIslandingSocket'

/**
 * Row colours, the Qt alarm overview's own (`AlarmOverview.update_display`): an
 * unseen alarm is loud, one that has been handled or has cleared is quiet, a
 * silenced one is greyed out. The whole row is tinted, as there.
 */
const ROW_BACKGROUND: Record<AlarmStatus, string> = {
  unseen: 'rgb(250, 100, 100)',
  acknowledged: 'rgb(255, 200, 200)',
  not_critical: 'rgb(255, 200, 200)',
  silenced: 'rgb(225, 225, 225)',
}

const STATUS_LABELS: Record<AlarmStatus, string> = {
  unseen: 'Unseen',
  acknowledged: 'Acknowledged',
  not_critical: 'Cleared',
  silenced: 'Silenced',
}

export function AlarmTable({
  alarms,
  selectedUuid,
  onSelect,
  onAcknowledge,
  onSilence,
  variant = 'focused',
  clock: given,
  readOnly = false,
  empty = 'No alarms raised.',
}: {
  alarms: Alarm[]
  /** The alarm whose details are open, if any. */
  selectedUuid?: string | null
  /** Toggles the details. Passing null closes them. */
  onSelect?: (uuid: string | null) => void
  onAcknowledge: (uuid: string) => void
  onSilence: (uuid: string) => void
  /** The dock shows the Qt table's three columns and leaves the operator
   *  actions to the details it opens; focused, they are on the row too. */
  variant?: PanelVariant
  /** How times are written; the monitor's (`useClock`) if left out. */
  clock?: Clock
  /** No operator actions on the rows (the alarm history's). */
  readOnly?: boolean
  /** What an empty table says. */
  empty?: string
}) {
  const compact = variant === 'dashboard'
  const actions = !compact && !readOnly
  const columns = actions ? 4 : 3
  const monitorClock = useClock()
  const clock = given ?? monitorClock
  return (
    <Table className={tableDensity(variant)}>
      <TableHeader>
        <TableRow>
          <TableHead>{clock.heading('Time')}</TableHead>
          <TableHead>App</TableHead>
          <TableHead>Alarm status</TableHead>
          {actions && <TableHead className="text-right">Actions</TableHead>}
        </TableRow>
      </TableHeader>
      <TableBody>
        {alarms.map((alarm) => (
          <TableRow
            key={alarm.uuid}
            aria-selected={selectedUuid === alarm.uuid}
            className={cn(
              onSelect && 'cursor-pointer',
              // An inset bar rather than a background: the background is the
              // alarm's status and has to stay readable on the selected row.
              selectedUuid === alarm.uuid && 'shadow-[inset_4px_0_0_0_rgb(0,0,0)]',
            )}
            // Inline, so the shared row's hover tint does not replace a colour
            // that carries meaning; and with its own text colour, since these
            // are light backgrounds whatever the page theme is.
            style={{ background: ROW_BACKGROUND[alarm.status], color: 'rgb(0, 0, 0)' }}
            onClick={
              onSelect
                ? () => onSelect(selectedUuid === alarm.uuid ? null : alarm.uuid)
                : undefined
            }
          >
            {/* A replay's and the history's carry their date: wrapped, or they would push the status out of the dock. */}
            <TableCell className={cn('tabular-nums', (clock.utc || given !== undefined) && 'whitespace-normal')}>
              {clock.between(alarm.t_start, alarm.t_end ?? null)}
            </TableCell>
            <TableCell className="font-medium">{alarm.app_name}</TableCell>
            <TableCell>{STATUS_LABELS[alarm.status]}</TableCell>
            {actions && (
              <TableCell
                className="space-x-2 text-right"
                onClick={(e) => e.stopPropagation()}
              >
                <Button
                  size="sm"
                  variant="outline"
                  disabled={alarm.status !== 'unseen'}
                  onClick={() => onAcknowledge(alarm.uuid)}
                >
                  Acknowledge
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={alarm.status === 'silenced'}
                  onClick={() => onSilence(alarm.uuid)}
                >
                  Silence
                </Button>
              </TableCell>
            )}
          </TableRow>
        ))}
        {alarms.length === 0 && (
          <TableRow>
            <TableCell
              colSpan={columns}
              className="h-16 text-center text-muted-foreground"
            >
              {empty}
            </TableCell>
          </TableRow>
        )}
      </TableBody>
    </Table>
  )
}
