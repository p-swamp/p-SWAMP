/**
 * What a player's status lets its controls do, shared by every page with a
 * player (the PMU test streamer, the grid monitor).
 *
 * Structural rather than the generated `PlayerStatus`: Node runs this file's
 * unit test without the `@/` alias, and only these fields matter here.
 */
export interface PlayerFlags {
  mode: 'live' | 'replay'
  paused: boolean
  can_seek: boolean
}

export interface PlayerView {
  /** On a live source, which has no transport controls. */
  live: boolean
  /** A recording is playing. */
  playing: boolean
  /** Play, pause, step forward and speed apply. */
  controls: boolean
  /** Seek, step back and the timeline apply too. */
  canSeek: boolean
}

export function playerView(player: PlayerFlags | undefined, connected: boolean): PlayerView {
  const live = player?.mode === 'live'
  // Before the first status there is nothing to control: what it is is not known.
  const controls = connected && player !== undefined && !live
  return {
    live,
    playing: player !== undefined && !player.paused && !live,
    controls,
    canSeek: controls && player?.can_seek === true,
  }
}
