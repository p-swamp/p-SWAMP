/** What the map's badge says of the grid. */
export type GridStatus = 'offline' | 'off-grid' | 'not-assessed' | 'islands' | 'intact'

/**
 * The grid is intact only when the detector has assessed it and found one
 * system. Without an assessment (it has just started, a replay was moved or
 * cannot be opened), or with one that could place no station, nothing is known
 * of it, which must not read as all clear.
 */
export function gridStatus(
  connected: boolean,
  offTheGrid: boolean,
  islands: { index: number; stations: string[] }[] | undefined,
): GridStatus {
  if (!connected) return 'offline'
  if (offTheGrid) return 'off-grid'
  if (!islands?.some((island) => island.stations.length > 0)) return 'not-assessed'
  return islands.some((island) => island.index > 0) ? 'islands' : 'intact'
}
