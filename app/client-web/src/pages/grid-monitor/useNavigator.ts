import { useMemo } from 'react'

import { playerView } from '@/components/playback/playerView'

import { useSetMonitorTime } from './monitorTime'
import type { Recorded } from './overview'
import { usePlayerData } from './player/playerContext'
import { useRecorded } from './time-window/useRecorded'

/**
 * One way of looking back, as the time navigator (the player's bar: its row
 * and `TimeSlider`) moves through it. The navigator is the same for both; what
 * differs is the backend, one per role:
 *
 * - `past`: the live grid's past (`?time=past&at=`). The playhead is the URL's,
 *   moved by a navigation; the panels fetch the state at it, from whichever
 *   sources hold the past (`[past]`: a recorder, or a remote history), and so
 *   does the band. Its alarms and outages are the recorded ones. It ends at
 *   now, which moves on.
 * - `replay`: another history, played in this browser's run. The playhead is
 *   the player's cursor, moved by a seek; the panels get the replay down their
 *   sockets, and the band is read from that history by name. Its alarms and
 *   outages are the replay's own, as its feed has them (none is recorded). It
 *   ends where the history does, and its times are UTC, as the player's are.
 */
export type Navigator = {
  role: 'past' | 'replay'
  /** The playhead, epoch seconds. */
  at: number
  /** What there is to show: the past's frames' coverage, or the history's. */
  covered: Recorded | null
  /** Where the span can end at the latest; `null`: now, which moves on. */
  limit: number | null
  /** Move the playhead. */
  go: (at: number) => void
  /** The history the band is read from, by name; `null`: the past's frames. */
  source: string | null
  /** Whether alarms and outages are read from the recorders, rather than being the feed's. */
  recorded: boolean
  /** Whether times are written and typed in UTC. */
  utc: boolean
}

/** The live grid's past at `at`. */
export function usePastNavigator(at: number): Navigator {
  const setTime = useSetMonitorTime()
  const covered = useRecorded()
  return useMemo(
    () => ({
      role: 'past',
      at,
      covered,
      limit: null,
      go: (next: number) => setTime({ mode: 'past', at: next }),
      source: null,
      recorded: true,
      utc: false,
    }),
    [at, covered, setTime],
  )
}

const epoch = (iso: string | null | undefined): number | null => (iso ? Date.parse(iso) / 1000 : null)

/** This browser's replay of a history; `null` while the player is on a live source. */
export function useReplayNavigator(): Navigator | null {
  const { state, connected, commands } = usePlayerData()
  const player = state?.player
  const view = playerView(player, connected)
  const start = epoch(player?.coverage_start)
  const end = epoch(player?.coverage_end)
  const at = epoch(player?.cursor) ?? start
  const source = player?.source ?? null
  const playing = view.playing
  const { seek } = commands
  return useMemo(() => {
    if (!view.canSeek || at === null || source === null) return null
    return {
      role: 'replay',
      at,
      covered: { start, end },
      limit: end,
      // A seek keeps playing what was playing, and lands paused what was paused.
      go: (next: number) => seek(new Date(next * 1000).toISOString(), null, playing),
      source,
      recorded: false,
      utc: true,
    }
  }, [view.canSeek, at, start, end, source, playing, seek])
}
