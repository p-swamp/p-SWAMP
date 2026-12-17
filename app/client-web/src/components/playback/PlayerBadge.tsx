import { WifiOffIcon } from 'lucide-react'

import type { PlayerView } from './playerView'
import type { PlayerStatus } from './types'
import { Badge } from '@/components/ui/badge'

/** What the player is reading: LIVE, a recording and whether it plays, or
 *  nothing while the socket is down or has yet to say. */
export function PlayerBadge({
  player,
  view,
  connected,
}: {
  player: PlayerStatus | undefined
  view: PlayerView
  connected: boolean
}) {
  if (connected && view.live) {
    return (
      <Badge className="bg-red-600 text-white" aria-label="Live">
        <span className="size-2 animate-pulse rounded-full bg-white" aria-hidden />
        LIVE
      </Badge>
    )
  }
  if (connected && player === undefined) {
    return (
      <Badge variant="outline" className="text-muted-foreground">
        Connecting…
      </Badge>
    )
  }
  if (connected) {
    return (
      <Badge variant={view.playing ? 'default' : 'secondary'}>
        Recorded · {player?.ended ? 'Ended' : view.playing ? 'Playing' : 'Paused'}
      </Badge>
    )
  }
  return (
    <Badge variant="outline" className="text-muted-foreground">
      <WifiOffIcon className="size-3" />
      Offline
    </Badge>
  )
}
