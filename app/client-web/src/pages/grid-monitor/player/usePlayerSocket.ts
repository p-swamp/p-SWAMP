import { useCallback, useMemo } from 'react'

import type { Wire } from '@/api/wire'
import type { PlaybackCommands } from '@/components/playback/types'
import { useServerSocket } from '@/hooks/useServerSocket'
import { fireCommand, postCommand } from '@/lib/commands'
import { PLAYER_API_PATH, PLAYER_WS_PATH } from '@/lib/servers'

/** What `/api/player/ws` pushes when this browser's player changes. */
export type PlayerState = Wire['PlayerState']

const fire = (promise: Promise<void>) => fireCommand('player', promise)

/**
 * This browser's player in the grid monitor: which source its monitor reads,
 * and the commands that steer it.
 *
 * The socket also holds the browser's run on the server, so a replay lasts as
 * long as a monitor page is open. A command that does not apply now is a 409,
 * which `fireCommand` logs; the bar renders its controls from `player`, so it
 * does not offer one.
 *
 * A browser the server refuses a run (it is at its cap) reads the live grid, so
 * its `state` is null then, not the replay it may have had before.
 */
export function usePlayerSocket() {
  const { message, status, connected } = useServerSocket<PlayerState>(PLAYER_WS_PATH)

  const play = useCallback(() => fire(postCommand(`${PLAYER_API_PATH}/play`)), [])
  const pause = useCallback(() => fire(postCommand(`${PLAYER_API_PATH}/pause`)), [])
  const step = useCallback(
    (n: number) => fire(postCommand(`${PLAYER_API_PATH}/step`, { body: { n } })),
    [],
  )
  const seek = useCallback(
    (at: string, until: string | null = null, playing = false) =>
      fire(postCommand(`${PLAYER_API_PATH}/seek`, { body: { at, until, play: playing } })),
    [],
  )
  const setSpeed = useCallback(
    (speed: number) => fire(postCommand(`${PLAYER_API_PATH}/speed`, { body: { speed } })),
    [],
  )
  const switchSource = useCallback(
    (name: string) => fire(postCommand(`${PLAYER_API_PATH}/source`, { body: { name } })),
    [],
  )
  const commands: PlaybackCommands = useMemo(
    () => ({ play, pause, step, seek, setSpeed, switchSource }),
    [play, pause, step, seek, setSpeed, switchSource],
  )

  const refused = status.kind === 'offline' && status.refused === true
  return { state: refused ? null : message, status, connected, commands }
}
