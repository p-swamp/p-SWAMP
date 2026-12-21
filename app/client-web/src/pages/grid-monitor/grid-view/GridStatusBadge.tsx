import { AlertTriangleIcon, CheckCircle2Icon, CircleDashedIcon, MapPinOffIcon, WifiOffIcon } from 'lucide-react'

import { Badge } from '@/components/ui/badge'

import type { GridStatus } from './gridStatus'

/** What is known of the grid (`gridStatus`), for the title bar of every view
 *  that says it: the map and the islands dock. */
export function GridStatusBadge({
  grid,
  separated,
}: {
  grid: GridStatus
  /** How many islands have split off. */
  separated: number
}) {
  switch (grid) {
    case 'islands':
      return (
        <Badge className="border-transparent bg-red-600/20 text-red-700 dark:text-red-400">
          <AlertTriangleIcon className="size-3" />
          {separated} island{separated > 1 ? 's' : ''}
        </Badge>
      )
    case 'intact':
      return (
        <Badge className="border-transparent bg-emerald-600/15 text-emerald-700 dark:text-emerald-400">
          <CheckCircle2Icon className="size-3" />
          Intact
        </Badge>
      )
    case 'off-grid':
      return (
        <Badge variant="outline" className="text-muted-foreground">
          <MapPinOffIcon className="size-3" />
          Not on this grid
        </Badge>
      )
    case 'not-assessed':
      return (
        <Badge variant="outline" className="text-muted-foreground">
          <CircleDashedIcon className="size-3" />
          Not assessed
        </Badge>
      )
    case 'offline':
      return (
        <Badge variant="outline" className="text-muted-foreground">
          <WifiOffIcon className="size-3" />
          Offline
        </Badge>
      )
  }
}
