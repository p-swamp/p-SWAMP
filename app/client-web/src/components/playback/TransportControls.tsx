import type { ReactNode } from 'react'
import { PauseIcon, PlayIcon, SkipBackIcon, SkipForwardIcon } from 'lucide-react'

import type { PlayerView } from './playerView'
import type { PlaybackCommands, PlayerStatus } from './types'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { cn } from '@/lib/utils'

const SPEEDS = ['0.5', '1', '2', '5']

/**
 * Step back, play, pause, step forward and the speed, each enabled only when
 * the player's status says it applies. `children` go after them: an app's own
 * controls (the streamer's "Play next 1 s"). `compact` is the size for a
 * toolbar.
 */
export function TransportControls({
  player,
  view,
  commands,
  compact = false,
  className,
  children,
}: {
  player: PlayerStatus | undefined
  view: PlayerView
  commands: Pick<PlaybackCommands, 'play' | 'pause' | 'step' | 'setSpeed'>
  compact?: boolean
  className?: string
  children?: ReactNode
}) {
  const { controls, canSeek, playing } = view
  const icon = compact ? 'icon-sm' : 'icon'
  return (
    <div className={cn('flex flex-wrap items-center justify-center gap-2', compact && 'gap-1', className)}>
      <Button variant="outline" size={icon} aria-label="Step back" disabled={!canSeek} onClick={() => commands.step(-1)}>
        <SkipBackIcon />
      </Button>
      <Button variant={controls && !playing ? 'default' : 'outline'} size={icon} aria-label="Play" disabled={!controls} onClick={commands.play}>
        <PlayIcon />
      </Button>
      <Button variant={playing ? 'default' : 'outline'} size={icon} aria-label="Pause" disabled={!controls} onClick={commands.pause}>
        <PauseIcon />
      </Button>
      <Button variant="outline" size={icon} aria-label="Step forward" disabled={!controls} onClick={() => commands.step(1)}>
        <SkipForwardIcon />
      </Button>
      <Select value={player ? String(player.speed) : '1'} onValueChange={(value) => commands.setSpeed(Number(value))} disabled={!controls}>
        <SelectTrigger size={compact ? 'sm' : 'default'} className={compact ? 'w-20' : 'w-24'} aria-label="Speed">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {SPEEDS.map((speed) => (
            <SelectItem key={speed} value={speed}>
              {speed}×
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {children}
    </div>
  )
}
