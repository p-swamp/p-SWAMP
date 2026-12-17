/**
 * Whether a replay's stations are on the grid the map draws.
 *
 * The map is the grid in the CIM graph, the live grid's, and the only one the
 * server has; a history may come from another grid (the remote data stub's
 * stations are Nordic44's, whatever grid is loaded), and then nothing it says can be drawn on
 * that map. Frames are tied to the grid by their station names, so one station
 * that is a bus is enough to draw it.
 *
 * `null` while no station is known yet: undecided, which keeps the map.
 */
export function onTheGrid(stations: Iterable<string>, buses: Iterable<string>): boolean | null {
  const names = new Set([...buses].map((name) => name.trim()))
  let any = false
  for (const station of stations) {
    any = true
    if (names.has(station.trim())) return true
  }
  return any ? false : null
}
