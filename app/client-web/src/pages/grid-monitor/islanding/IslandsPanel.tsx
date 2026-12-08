import { AlertTriangleIcon, CheckCircle2Icon } from 'lucide-react'

import { Badge } from '@/components/ui/badge'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'

import { Panel } from '../Panel'
import { islandColor, islandName } from '../palette'
import { tableDensity } from '../variant'
import { useIslandingData } from './islandingContext'

/**
 * The islands the detector last reported: each in the colour it has on the map
 * and among the phasors, with its stations and its mean frequency over the
 * window it assessed. The legend on the map says the same in brief; this is
 * the whole of it, every station named.
 */
export function IslandsPanel() {
  const { state, status, connected } = useIslandingData()
  const islanding = state?.islanding
  const islands = islanding?.islands ?? []
  const separated = islands.filter((island) => island.index > 0).length

  return (
    <Panel
      title="Islands"
      status={status}
      ready={connected && islanding != null}
      minBodyClass="min-h-[120px]"
      contentClassName="p-0"
      badge={
        separated > 0 ? (
          <Badge className="border-transparent bg-red-600/20 text-red-700 dark:text-red-400">
            <AlertTriangleIcon className="size-3" />
            {separated} island{separated > 1 ? 's' : ''}
          </Badge>
        ) : (
          <Badge className="border-transparent bg-emerald-600/15 text-emerald-700 dark:text-emerald-400">
            <CheckCircle2Icon className="size-3" />
            Intact
          </Badge>
        )
      }
    >
      <Table className={tableDensity('dashboard')}>
        <TableHeader>
          <TableRow>
            <TableHead>Island</TableHead>
            <TableHead className="text-right">Stations</TableHead>
            <TableHead className="text-right">f [Hz]</TableHead>
            <TableHead>Named</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {islands.map((island) => (
            <TableRow key={island.index}>
              <TableCell className="font-medium whitespace-nowrap">
                <span
                  className="mr-1.5 inline-block size-2.5 rounded-full ring-1 ring-foreground/20"
                  style={{ background: islandColor(island.index) }}
                />
                {islandName(island.index)}
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {island.stations.length}
              </TableCell>
              <TableCell className="text-right tabular-nums">
                {island.mean_freq !== null ? island.mean_freq.toFixed(3) : '–'}
              </TableCell>
              <TableCell className="font-mono text-xs whitespace-normal">
                {/* The main system is the rest of the grid: listing it would
                    be listing every station. */}
                {island.index > 0 ? island.stations.join(', ') : 'the rest'}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Panel>
  )
}
