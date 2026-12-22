import type { ReactNode } from 'react'

import { PlayerBadge } from '@/components/playback/PlayerBadge'
import { playerView } from '@/components/playback/playerView'
import { SourcePicker } from '@/components/playback/SourcePicker'
import { formatUtc } from '@/components/playback/time'
import { TransportControls } from '@/components/playback/TransportControls'
import { cn } from '@/lib/utils'

import { useMonitorTime } from '../monitorTime'
import { TimeSlider } from '../TimeSlider'
import type { TimelineEvent } from '../timeline'
import { type Navigator, usePastNavigator, useReplayNavigator } from '../useNavigator'
import { useTimeline } from '../useTimeline'
import { usePlayerData } from './playerContext'
import { GoToPastButton, PlayheadControls, RECORDED_COLOURS, RecordedBadge, RecordedTime } from './RecordedTime'

/**
 * What this browser's monitor shows, and the controls to change it: one bar
 * for every way of looking back, and one time navigator over both of them
 * (`useNavigator`). One row with the badge, the sources and, on a history,
 * the transport, the instant played, typed or stepped, under it the slider
 * over the history (`ReplayTime`); on the live grid, the way into its past
 * (History); at a past time (`?time=past&at=`, History, an alarm's "Show
 * details"), the instant shown, typed or stepped, and the way back to live,
 * under it the slider (`PastTime`).
 *
 * On the live grid every browser sees the same thing. A replay is this
 * browser's alone, alarms included, which the row says while one plays.
 *
 * `slider`: whether to draw the slider and the events, which read the
 * islanding and time-window providers: the shell has them, a focused route
 * not, so there the past is typed and stepped only.
 */
export function PlayerBar({ className, slider = false }: { className?: string; slider?: boolean }) {
  const { state, status, connected, commands } = usePlayerData()
  const player = state?.player
  const view = playerView(player, connected)
  const time = useMonitorTime()
  const past = time.mode === 'past' ? time.at : null

  const head = (
    <>
      {past !== null ? <RecordedBadge /> : <PlayerBadge player={player} view={view} connected={connected} />}
      <SourcePicker
        className="p-0.5"
        player={player}
        connected={connected}
        // Not red at a past time: the source is the live grid, but what is shown is not live.
        live={view.live && past === null}
        switchSource={commands.switchSource}
      />
      {time.mode === 'live' && view.live && connected && <GoToPastButton />}
    </>
  )
  const tail = (
    <>
      {player?.error && <span className="text-destructive">{player.error}</span>}
      {status.kind === 'offline' && (
        <span className="text-destructive" data-testid="player-offline">
          {status.label}
          {status.refused && ' Until then this browser shows the live grid and cannot replay.'}
        </span>
      )}
    </>
  )
  const section = cn(
    'flex shrink-0 flex-col gap-1.5 rounded-md border px-2.5 py-1.5',
    past !== null && RECORDED_COLOURS,
    className,
  )
  const row = 'flex flex-wrap items-center gap-2 text-xs'

  if (past !== null) {
    return (
      <section aria-label="Player" className={section}>
        {slider ? (
          <PastTime at={past} head={head} tail={tail} row={row} />
        ) : (
          <div className={row}>
            {head}
            <RecordedTime at={past} />
            {tail}
          </div>
        )}
      </section>
    )
  }

  return (
    <section aria-label="Player" className={section}>
      {slider && view.canSeek ? (
        <ReplayTime head={head} tail={tail} row={row} />
      ) : (
        <div className={row}>
          {head}
          {player && !view.live && <ReplayRow />}
          {tail}
        </div>
      )}
    </section>
  )
}

/**
 * A replay's part of the row: the transport, the instant played, and, while
 * it can be sought, the playhead typed in UTC or stepped (`PlayheadControls`,
 * as at a past time, through a seek), given the span's `events` to skip to.
 */
function ReplayRow({ events }: { events?: TimelineEvent[] }) {
  const { state, connected, commands } = usePlayerData()
  const player = state?.player
  const view = playerView(player, connected)
  const nav = useReplayNavigator()
  if (!player) return null
  return (
    <>
      <TransportControls compact player={player} view={view} commands={commands} />
      <span className="tabular-nums text-muted-foreground" data-testid="player-cursor">
        {player.cursor ? formatUtc(player.cursor) : '—'}
      </span>
      {nav && <PlayheadControls at={nav.at} go={nav.go} limit={nav.limit} utc={nav.utc} events={events} />}
      <span className="text-muted-foreground">· this browser only</span>
    </>
  )
}

/**
 * The bar on a replay in the shell: the row, and under it the slider over the
 * history, the same navigator as at a past time with the replay as its
 * backend (`useReplayNavigator`: a seek moves it, the band is read from the
 * history by name, the alarms and outages are the replay's own).
 */
function ReplayTime({ head, tail, row }: { head: ReactNode; tail: ReactNode; row: string }) {
  const nav = useReplayNavigator()
  return (
    <>
      {nav ? (
        <ReplayNavigator nav={nav} head={head} tail={tail} row={row} />
      ) : (
        <div className={row}>
          {head}
          <ReplayRow />
          {tail}
        </div>
      )}
    </>
  )
}

/** Split off so that the timeline's hooks run only while there is a playhead to navigate. */
function ReplayNavigator({ nav, head, tail, row }: { nav: Navigator; head: ReactNode; tail: ReactNode; row: string }) {
  const timeline = useTimeline(nav)
  return (
    <>
      <div className={row}>
        {head}
        <ReplayRow events={timeline.events} />
        {tail}
      </div>
      <TimeSlider nav={nav} timeline={timeline} />
    </>
  )
}

/**
 * The bar at a past time in the shell: the row, with the span's events to skip
 * to, and under it the slider over that span. One timeline for both
 * (`useTimeline`), so the marks, the skips and the span agree; split off so
 * that its hooks, and their reads of the past, run only at a past time.
 */
function PastTime({ at, head, tail, row }: { at: number; head: ReactNode; tail: ReactNode; row: string }) {
  const nav = usePastNavigator(at)
  const timeline = useTimeline(nav)
  return (
    <>
      <div className={row}>
        {head}
        <RecordedTime at={at} events={timeline.events} />
        {tail}
      </div>
      <TimeSlider nav={nav} timeline={timeline} />
    </>
  )
}
