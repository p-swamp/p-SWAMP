import { PlayerBadge } from '@/components/playback/PlayerBadge'
import { playerView } from '@/components/playback/playerView'
import { SourcePicker } from '@/components/playback/SourcePicker'
import { formatUtc } from '@/components/playback/time'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Card, CardAction, CardContent, CardHeader, CardTitle } from '@/components/ui/card'

import { useIslandingDetectionSocket } from './useIslandingDetectionSocket'

/** The Islanding detection page (route `/islanding-detection`): the module's latest
 *  result, its status, and its alarm while one is active.
 *
 *  It reads the run this browser's grid monitor does, so it shows a replay while
 *  the monitor's player is on one: it says which source it reads, gives a
 *  replay's instants with their date (UTC, as the player does), and can switch
 *  back to the live grid itself. */
export function IslandingDetectionPage() {
  const { state, status, connected, switchSource } = useIslandingDetectionSocket()
  const player = state?.player
  const view = playerView(player, connected)
  const replay = player?.mode === 'replay'
  const result = state?.result?.result
  const alarm = state?.alarm
  const alarmActive = alarm?.type === 'init'

  return (
    <Card className="w-full max-w-md">
      <CardHeader>
        <CardTitle>Islanding</CardTitle>
        <CardAction>
          {player ? (
            <PlayerBadge player={player} view={view} connected={connected} />
          ) : (
            <Badge variant={connected ? 'default' : 'outline'}>{connected ? 'Online' : 'Offline'}</Badge>
          )}
        </CardAction>
      </CardHeader>
      <CardContent className="space-y-3">
        {player && player.sources.length > 1 && (
          <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            <SourcePicker player={player} connected={connected} live={view.live} switchSource={switchSource} />
            {replay && (
              <span className="tabular-nums" data-testid="player-cursor">
                {player.cursor ? formatUtc(player.cursor) : '—'}
              </span>
            )}
            {replay && <span>· this browser only</span>}
          </div>
        )}
        {player?.error && <div className="text-xs text-destructive">{player.error}</div>}
        {status.kind === 'offline' && <div className="text-xs text-destructive">{status.label}</div>}
        {result && (
          <div>
            Status:{' '}
            <Badge variant={result.status === 'OK' ? 'secondary' : 'destructive'} data-testid="status">
              {result.status}
            </Badge>
            {replay && state?.result && (
              <span className="text-xs text-muted-foreground"> at {formatUtc(state.result.timestamp, { ms: false })}</span>
            )}
          </div>
        )}
        {alarm && (
          <Alert variant={alarmActive ? 'destructive' : 'default'} data-testid="alarm">
            <AlertTitle>{alarmActive ? 'Alarm active' : 'Alarm cleared'}</AlertTitle>
            <AlertDescription>
              {alarm.message} (
              {replay ? formatUtc(alarm.timestamp, { ms: false }) : new Date(alarm.timestamp).toLocaleTimeString()})
            </AlertDescription>
          </Alert>
        )}
        {result ? (
          <div data-testid="result">
            {result.islands.length === 0 ? (
              <div className="text-2xl">No islands</div>
            ) : (
              <ul className="space-y-1">
                {result.islands.map((island, i) => (
                  <li key={i}>
                    <span className="font-medium">Island {i + 1}:</span>{' '}
                    <span className="text-gray-500">{island.stations.join(', ')}</span>
                    {island.mean_freq != null && (
                      <span className="text-gray-500"> ({island.mean_freq.toFixed(3)} Hz)</span>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
        ) : (
          <div className="text-gray-500">Waiting for the first result…</div>
        )}
        {result && result.unassigned.length > 0 && (
          <div className="text-gray-500" data-testid="unassigned">
            No data: {result.unassigned.join(', ')}
          </div>
        )}
      </CardContent>
    </Card>
  )
}
