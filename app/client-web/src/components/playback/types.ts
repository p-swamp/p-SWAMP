import type { Wire } from '@/api/wire'

/** Where a run's player is and which controls apply: the core's `PlayerStatus`. */
export type PlayerStatus = Wire['PlayerStatus']

/**
 * A player's commands, each a POST of its app's (`/playback/play` and so on).
 * Every app's own socket hook builds them with its literal paths, so
 * `postCommand` checks each against the contract.
 */
export interface PlaybackCommands {
  play: () => void
  pause: () => void
  /** Step `n` frames; negative steps back. */
  step: (n: number) => void
  /** Go to the instant `at` (ISO, UTC); with `until`, play only `[at, until)`. */
  seek: (at: string, until?: string | null, playing?: boolean) => void
  setSpeed: (speed: number) => void
  switchSource: (name: string) => void
}
