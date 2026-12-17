import { useCallback, useMemo, useState } from 'react'

import { fireCommand, postCommand } from '@/lib/commands'
import { PMU_STREAM_API_PATH, PMU_STREAM_WS_PATH } from '@/lib/servers'
import { useServerSocket } from '@/hooks/useServerSocket'
import type { Wire } from '@/api/wire'
import type { PlaybackCommands } from '@/components/playback/types'

/** What the server pushes on connect and after every change (`state_message`
 *  in app/server-python/src/pmu_test_streamer/api.py). Its parts are the core's
 *  own messages, generated from the same Python classes. */
export type PmuStreamState = Wire['PmuStreamState']
export type PmuHeader = Wire['PmuHeader']
export type PmuFrame = Wire['PmuFrame']

const fire = (promise: Promise<void>) => fireCommand('pmu-test-streamer', promise)

/**
 * The streamer's socket and commands. Each command is a POST that becomes a
 * typed command for this client's player or one of its modules; the effect
 * arrives as the next state. A player command that does not apply now is a
 * 409, which `fireCommand` logs; the page renders its controls from `player`
 * so it does not offer one. A module command is checked where the module runs.
 */
export function usePmuStreamSocket() {
  const { message, status, connected } = useServerSocket<PmuStreamState>(PMU_STREAM_WS_PATH)

  // Every frame carries its layout; keep the last one so the table keeps its
  // rows while no frame is at hand. Compared by header_id, a content hash.
  const [header, setHeader] = useState<PmuHeader | null>(null)
  const seen = message?.frame?.header
  if (seen && seen.header_id !== header?.header_id) setHeader(seen)

  const play = useCallback(() => fire(postCommand(`${PMU_STREAM_API_PATH}/playback/play`)), [])
  const pause = useCallback(() => fire(postCommand(`${PMU_STREAM_API_PATH}/playback/pause`)), [])
  const step = useCallback(
    (n: number) => fire(postCommand(`${PMU_STREAM_API_PATH}/playback/step`, { body: { n } })),
    [],
  )
  /** Go to the instant `at` (ISO, UTC); with `until`, play only `[at, until)`. */
  const seek = useCallback(
    (at: string, until: string | null = null, playing = false) =>
      fire(postCommand(`${PMU_STREAM_API_PATH}/playback/seek`, { body: { at, until, play: playing } })),
    [],
  )
  const setSpeed = useCallback(
    (speed: number) => fire(postCommand(`${PMU_STREAM_API_PATH}/playback/speed`, { body: { speed } })),
    [],
  )
  const switchSource = useCallback(
    (name: string) => fire(postCommand(`${PMU_STREAM_API_PATH}/playback/source`, { body: { name } })),
    [],
  )
  const commands: PlaybackCommands = useMemo(
    () => ({ play, pause, step, seek, setSpeed, switchSource }),
    [play, pause, step, seek, setSpeed, switchSource],
  )

  const setAutoPause = useCallback(
    (enabled: boolean) =>
      fire(postCommand(`${PMU_STREAM_API_PATH}/excursion/auto-pause`, { body: { enabled } })),
    [],
  )
  /** Summarize `[start, end)` (ISO, UTC) of the recording `source`. */
  const summarize = useCallback(
    (source: string, start: string, end: string) =>
      fire(postCommand(`${PMU_STREAM_API_PATH}/summary`, { body: { source, start, end } })),
    [],
  )

  return {
    state: message,
    header,
    status,
    connected,
    commands,
    setAutoPause,
    summarize,
  }
}
