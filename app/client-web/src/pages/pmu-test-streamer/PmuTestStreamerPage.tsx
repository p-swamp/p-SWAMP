import { usePmuStreamSocket } from './usePmuStreamSocket'
import { FrameTable } from './FrameTable'
import { PlayerBadge } from '@/components/playback/PlayerBadge'
import { playerView } from '@/components/playback/playerView'
import { SourcePicker } from '@/components/playback/SourcePicker'
import { Timeline } from '@/components/playback/Timeline'
import { addSeconds, formatUtc, secondsBetween } from '@/components/playback/time'
import { TransportControls } from '@/components/playback/TransportControls'
import { Alert, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardAction, CardContent, CardFooter, CardHeader, CardTitle } from '@/components/ui/card'

/**
 * The PMU test streamer (route `/pmu-test-streamer`): the server data
 * architecture's worked example, seen from the browser. It renders the frame at
 * the player's cursor, the stats module's result for it, the configured
 * sources, and the replay controls, all from the player's own status, so a
 * control that does not apply (any of them, while live) is disabled.
 */
export function PmuTestStreamerPage() {
  const { state, header, status, connected, commands, setAutoPause, summarize } = usePmuStreamSocket()

  const player = state?.player
  const view = playerView(player, connected)
  const { live, playing, controls, canSeek } = view
  const interval = header ? 1 / header.data_rate : 0.05
  // The next second from the frame at the cursor, cut at the coverage's end.
  const cursorAt = state?.frame?.timestamp ?? null
  const chunkSeconds = Math.min(1, secondsBetween(cursorAt, player?.coverage_end) ?? 0)
  const stats = state?.stats?.result
  const excursion = state?.excursion?.result
  const summary = state?.summary?.result

  return (
    <Card className="w-full max-w-3xl gap-0 overflow-visible">
      <CardHeader className="border-b">
        <CardTitle className="text-lg">PMU Test Streamer</CardTitle>
        <div className="text-gray-500">
          A PMU source through the core pipeline: source → frame statistics →
          excursion, with a range summary on request. E2E example and used for integration testing. <em> Do not use this page to do p-SWAMP experiments; use <code>pswamp new subapp</code> to generate a new
          page/subapp instead. 🙂</em>
          <table className="mt-3 text-sm [&_th]:pr-4 [&_th]:text-left [&_th]:font-medium">
            <tbody>
              <tr><th>f</th><td>frequency</td></tr>
              <tr><th>df</th><td>rate of change of frequency</td></tr>
              <tr><th>P</th><td>active power</td></tr>
              <tr><th>Q</th><td>reactive power</td></tr>
              <tr><th>v_dev</th><td>voltage deviation</td></tr>
              <tr><th>VUF</th><td>voltage unbalance</td></tr>
            </tbody>
          </table>
        </div>
        <CardAction className="self-center">
          <PlayerBadge player={player} view={view} connected={connected} />
        </CardAction>
      </CardHeader>

      <CardContent className="px-6 py-4">
        {connected && header ? (
          <FrameTable header={header} frame={state?.frame ?? null} />
        ) : (
          <div className="flex min-h-[152px] items-center justify-center">
            <Alert variant={status.kind === 'offline' && status.isError ? 'destructive' : 'default'} className="w-auto">
              <AlertTitle>{status.kind === 'online' ? 'Waiting for a frame…' : status.label}</AlertTitle>
            </Alert>
          </div>
        )}
        {player?.error && (
          <Alert variant="destructive" className="mt-3">
            <AlertTitle>{player.error}</AlertTitle>
          </Alert>
        )}
      </CardContent>

      <CardFooter className="flex-col gap-4 border-t pt-6">
        {/* The configured sources; the active one is pressed (red when live). */}
        <SourcePicker player={player} connected={connected} live={live} switchSource={commands.switchSource} />

        <div className="grid w-full grid-cols-[auto_1fr] items-center gap-x-3 gap-y-1 text-sm">
          <span className="text-right text-muted-foreground">Frame</span>
          <span className="tabular-nums" data-testid="frame-readout">
            {state?.frame ? `${live ? 'Live · ' : ''}${formatUtc(state.frame.timestamp)}` : '—'}
          </span>
          <span className="text-right text-muted-foreground">Stats</span>
          <span className="tabular-nums" data-testid="stats-readout">
            {stats?.mean_frequency_hz != null
              ? `mean f ${stats.mean_frequency_hz.toFixed(4)} Hz · spread ${stats.angle_spread_deg?.toFixed(2) ?? '—'}° · ${stats.n_stations} stations`
              : '—'}
          </span>
          <span className="text-right text-muted-foreground">Excursion</span>
          <span className="flex items-center gap-3 tabular-nums" data-testid="excursion-readout">
            {excursion ? (
              <>
                <Badge variant={excursion.in_band ? 'secondary' : 'destructive'}>
                  {excursion.in_band ? 'in band' : 'out of band'}
                </Badge>
                ±{(excursion.band_hz * 1000).toFixed(0)} mHz · {excursion.excursions} so far
              </>
            ) : (
              '—'
            )}
            <label className="ml-auto flex items-center gap-1 text-xs">
              <input
                type="checkbox"
                aria-label="Pause on excursion"
                checked={excursion?.auto_pause ?? false}
                disabled={!controls}
                onChange={(event) => setAutoPause(event.target.checked)}
              />
              pause on excursion
            </label>
          </span>
          <span className="text-right text-muted-foreground">Summary</span>
          <span className="flex items-center gap-3 tabular-nums" data-testid="summary-readout">
            {summary
              ? `${summary.source} · ${formatUtc(summary.start)} + ${(secondsBetween(summary.start, summary.end) ?? 0).toFixed(2)} s · ${summary.frames} frames · f ${summary.min_frequency_hz.toFixed(4)}–${summary.max_frequency_hz.toFixed(4)} Hz`
              : '—'}
            <Button
              variant="outline"
              size="sm"
              className="ml-auto"
              disabled={!connected || !player || !cursorAt}
              onClick={() => player && cursorAt && summarize(player.source, cursorAt, addSeconds(cursorAt, 1))}
            >
              Summarize next 1 s
            </Button>
          </span>
        </div>

        <Timeline player={player} cursorAt={cursorAt} interval={interval} playing={playing} canSeek={canSeek} seek={commands.seek} />

        <TransportControls player={player} view={view} commands={commands}>
          {/* A chunk: seek with an end. The player plays one second and stops there. */}
          <Button
            variant="outline"
            size="sm"
            disabled={!canSeek || !cursorAt || chunkSeconds <= 0}
            onClick={() => cursorAt && commands.seek(cursorAt, addSeconds(cursorAt, chunkSeconds), true)}
          >
            Play next 1 s
          </Button>
        </TransportControls>
      </CardFooter>
    </Card>
  )
}
