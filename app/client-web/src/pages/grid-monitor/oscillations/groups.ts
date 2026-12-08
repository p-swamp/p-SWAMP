/**
 * Coherent groups of a mode shape: which stations swing together.
 *
 * A mode shape gives each station a complex number, its share of the
 * oscillation (magnitude, largest 1) and its phase. Stations whose numbers lie
 * close together in the complex plane swing together; a few representatives,
 * far apart, stand for the groups, and every other station joins the
 * representative nearest to it. That is what the oscillation dashboard colours
 * the map, the traces and the compass by.
 *
 * Pure functions of the shape, with no React and no DOM, so they are unit
 * tested on their own (`groups.test.ts`).
 */

/** A mode shape as the wire carries it: per station, magnitude and angle, each
 *  null where the station was never estimated. */
export type ModeShape = {
  stations: string[]
  magnitude: (number | null)[]
  angleDeg: (number | null)[]
}

export type CoherentGroups = {
  /** Each station's group: the index of its representative. Stations with no
   *  estimate are left out. Keyed by the station's name, trimmed. */
  groupOf: Map<string, number>
  /** One station per group, the first the one that swings most. */
  representatives: string[]
}

/** Never more groups than this: three colours are what a traces plot and a
 *  map can carry and still be read at a glance. */
export const MAX_GROUPS = 3

/**
 * A further group is only worth having if its representative is at least this
 * far, in the complex plane, from every representative picked so far, as a
 * share of the largest magnitude. Below it, a "group" is noise around one
 * already picked.
 */
export const MIN_SEPARATION = 0.25

type Point = { station: string; re: number; im: number }

/** The stations that have an estimate, as points in the complex plane. */
export function shapePoints(shape: ModeShape): Point[] {
  const points: Point[] = []
  shape.stations.forEach((station, i) => {
    const magnitude = shape.magnitude[i]
    const angle = shape.angleDeg[i]
    if (magnitude == null || angle == null || !Number.isFinite(magnitude)) return
    const theta = (angle * Math.PI) / 180
    points.push({
      station: station.trim(),
      re: magnitude * Math.cos(theta),
      im: magnitude * Math.sin(theta),
    })
  })
  return points
}

const distance = (a: Point, b: Point) => Math.hypot(a.re - b.re, a.im - b.im)

/**
 * Up to `k` representatives, by farthest-point sampling: the station that
 * swings most, then, again and again, the station farthest from all those
 * picked, while it is at least `minSeparation` (of the largest magnitude) from
 * them. Ties go to the station listed first, so the result does not depend on
 * anything but the shape.
 */
export function pickRepresentatives(
  shape: ModeShape,
  k: number = MAX_GROUPS,
  minSeparation: number = MIN_SEPARATION,
): string[] {
  const points = shapePoints(shape)
  if (points.length === 0 || k < 1) return []

  let first = points[0]
  for (const point of points) {
    if (Math.hypot(point.re, point.im) > Math.hypot(first.re, first.im)) first = point
  }
  const largest = Math.hypot(first.re, first.im)
  if (largest === 0) return [first.station]

  const picked = [first]
  while (picked.length < k) {
    let best: Point | null = null
    let bestDistance = -1
    for (const point of points) {
      const nearest = Math.min(...picked.map((rep) => distance(point, rep)))
      if (nearest > bestDistance) {
        best = point
        bestDistance = nearest
      }
    }
    if (!best || bestDistance < minSeparation * largest) break
    picked.push(best)
  }
  return picked.map((point) => point.station)
}

/**
 * Every station with an estimate, in the group of the representative nearest
 * to it in the complex plane. Representatives with no estimate in this shape
 * get no stations, but keep their index.
 */
export function assignGroups(shape: ModeShape, representatives: string[]): CoherentGroups {
  const points = shapePoints(shape)
  const byStation = new Map(points.map((point) => [point.station, point]))
  const reps = representatives.map((station) => byStation.get(station.trim()))
  const groupOf = new Map<string, number>()
  for (const point of points) {
    let group = -1
    let best = Infinity
    reps.forEach((rep, index) => {
      if (!rep) return
      const d = distance(point, rep)
      if (d < best) {
        best = d
        group = index
      }
    })
    if (group >= 0) groupOf.set(point.station, group)
  }
  return { groupOf, representatives: representatives.map((station) => station.trim()) }
}

/** The coherent groups of a shape: `pickRepresentatives`, then `assignGroups`. */
export function coherentGroups(
  shape: ModeShape,
  k: number = MAX_GROUPS,
  minSeparation: number = MIN_SEPARATION,
): CoherentGroups {
  return assignGroups(shape, pickRepresentatives(shape, k, minSeparation))
}
