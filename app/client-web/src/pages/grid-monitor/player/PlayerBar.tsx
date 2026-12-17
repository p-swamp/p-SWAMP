import { useState } from 'react'
import { ChevronDownIcon, ChevronUpIcon } from 'lucide-react'

import { PlayerBadge } from '@/components/playback/PlayerBadge'
import { playerView } from '@/components/playback/playerView'
import { SourcePicker } from '@/components/playback/SourcePicker'
import { Timeline } from '@/components/playback/Timeline'
import { formatUtc } from '@/components/playback/time'
import { TransportControls } from '@/components/playback/TransportControls'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

import { usePlayerData } from './playerContext'

/**
 * What this browser's monitor shows, and the controls to change it: one row
 * with the badge, the sources and, on a history, the transport and the
 * instant played; under it the history's timeline, which folds away.
 *
 * On the live grid every browser sees the same thing. A replay is this
 * browser's alone, alarms included, which the row says while one plays.
 */
export function PlayerBar({ className }: { className?: string }) {
  const { state, status, connected, commands } = usePlayerData()
  const player = state?.player
  const view = playerView(player, connected)
  const [timeline, setTimeline] = useState(true)
  const interval = state?.data_rate ? 1 / state.data_rate : 0.02

  return (
    <section
      aria-label="Player"
      className={cn('flex shrink-0 flex-col gap-1.5 rounded-md border px-2.5 py-1.5', className)}
    >
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <PlayerBadge player={player} view={view} connected={connected} />
        <SourcePicker
          className="p-0.5"
          player={player}
          connected={connected}
          live={view.live}
          switchSource={commands.switchSource}
        />
        {player && !view.live && (
          <>
            <TransportControls compact player={player} view={view} commands={commands} />
            <span className="tabular-nums text-muted-foreground" data-testid="player-cursor">
              {player.cursor ? formatUtc(player.cursor) : '—'}
            </span>
            <span className="text-muted-foreground">· this browser only</span>
          </>
        )}
        {player?.error && <span className="text-destructive">{player.error}</span>}
        {status.kind === 'offline' && (
          <span className="text-destructive" data-testid="player-offline">
            {status.label}
            {status.refused && ' Until then this browser shows the live grid and cannot replay.'}
          </span>
        )}
        {view.canSeek && (
          <Button
            variant="ghost"
            size="xs"
            className="ml-auto"
            aria-expanded={timeline}
            onClick={() => setTimeline(!timeline)}
          >
            Timeline
            {timeline ? <ChevronUpIcon /> : <ChevronDownIcon />}
          </Button>
        )}
      </div>
      {view.canSeek && timeline && (
        <Timeline
          player={player}
          cursorAt={player?.cursor ?? null}
          interval={interval}
          playing={view.playing}
          canSeek={view.canSeek}
          seek={commands.seek}
        />
      )}
    </section>
  )
}
