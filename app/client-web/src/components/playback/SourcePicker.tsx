import type { PlayerStatus } from './types'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

/** The player's sources, the active one pressed (red when live). A click on
 *  another switches to it: a recording lands paused at its start, a live feed
 *  is followed from now. */
export function SourcePicker({
  player,
  connected,
  live,
  switchSource,
  className,
}: {
  player: PlayerStatus | undefined
  connected: boolean
  live: boolean
  switchSource: (name: string) => void
  className?: string
}) {
  return (
    <div role="group" aria-label="Source" className={cn('inline-flex items-center gap-1 rounded-lg border p-1', className)}>
      {(player?.sources ?? []).map((name) => {
        const active = player?.source === name
        return (
          <Button
            key={name}
            size="sm"
            variant={active ? 'default' : 'ghost'}
            className={active && live ? 'bg-red-600 text-white hover:bg-red-600/90' : undefined}
            aria-pressed={active}
            disabled={!connected}
            onClick={() => !active && switchSource(name)}
          >
            {name}
          </Button>
        )
      })}
    </div>
  )
}
