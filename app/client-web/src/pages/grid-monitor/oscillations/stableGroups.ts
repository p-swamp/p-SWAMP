import {
  assignGroups,
  type CoherentGroups,
  type ModeShape,
  pickRepresentatives,
  shapePoints,
} from './groups.ts'

/**
 * Group colours that hold still while a mode's shape is re-estimated about
 * once a second.
 *
 * Picked afresh on every estimate, two nearly equal candidates for a
 * representative would trade places from one update to the next, and the
 * colours of whole areas on the map and in the traces would flicker. So the
 * representatives in use are kept until a different set has been picked
 * `CONFIRM_UPDATES` times running, and a colour belongs to a representative
 * (for this mode): when the set changes, the representatives that stay keep
 * their colours and only a new one takes a free colour.
 *
 * A pure step (`stabiliseGroups`), so it is unit tested on its own
 * (`stableGroups.test.ts`); `useCoherentGroups` runs it for a component.
 */

/** The groups' colours, from the island palette chosen for the plots' dark
 *  teal: blue, red and lime, apart at a glance on the map and in a trace. */
export const GROUP_COLORS = ['#4876ff', '#ff5050', '#caff70'] as const

/** How many updates running a new set of representatives must be picked
 *  before it replaces the one in use. */
export const CONFIRM_UPDATES = 3

export type GroupMemory = {
  modeId: number
  /** The representatives in use, in group order. */
  representatives: string[]
  /** Each representative's colour, for this mode, including ones no longer in
   *  use: one that comes back gets its colour back if it is free. */
  colorOf: Record<string, string>
  /** A different set picked lately, and how many updates running. */
  candidate: string[] | null
  seen: number
}

export type StableGroups = CoherentGroups & {
  /** Each group's colour, by group index. */
  colors: string[]
}

const sameSet = (a: string[], b: string[]) =>
  a.length === b.length && a.every((station) => b.includes(station))

/** Colours for `representatives`: each keeps the one it had if no other has
 *  taken it, and the rest take the free ones in palette order. */
function colorsFor(
  representatives: string[],
  previous: Record<string, string>,
): Record<string, string> {
  const colorOf = { ...previous }
  const used = new Set<string>()
  for (const station of representatives) {
    const own = previous[station]
    if (own && !used.has(own)) used.add(own)
    else delete colorOf[station]
  }
  for (const station of representatives) {
    if (colorOf[station]) continue
    const free = GROUP_COLORS.find((color) => !used.has(color)) ?? GROUP_COLORS[0]
    colorOf[station] = free
    used.add(free)
  }
  return colorOf
}

/**
 * One update: the groups to show for `shape` of mode `modeId`, and the memory
 * to pass to the next update. Start with `memory` null; a new mode starts
 * over.
 */
export function stabiliseGroups(
  memory: GroupMemory | null,
  modeId: number,
  shape: ModeShape,
  confirm: number = CONFIRM_UPDATES,
): { memory: GroupMemory; groups: StableGroups } {
  const fresh = pickRepresentatives(shape)
  const estimated = new Set(shapePoints(shape).map((point) => point.station))

  let next: GroupMemory
  if (!memory || memory.modeId !== modeId) {
    next = { modeId, representatives: fresh, colorOf: colorsFor(fresh, {}), candidate: null, seen: 0 }
  } else if (sameSet(fresh, memory.representatives)) {
    next = { ...memory, candidate: null, seen: 0 }
  } else {
    const seen = memory.candidate && sameSet(memory.candidate, fresh) ? memory.seen + 1 : 1
    // Representatives that are no longer estimated cannot stand for anything:
    // then there is nothing to hold on to.
    const stale = !memory.representatives.some((station) => estimated.has(station))
    if (seen >= confirm || stale) {
      next = {
        modeId,
        representatives: fresh,
        colorOf: colorsFor(fresh, memory.colorOf),
        candidate: null,
        seen: 0,
      }
    } else {
      next = { ...memory, candidate: fresh, seen }
    }
  }

  const groups = assignGroups(shape, next.representatives)
  return {
    memory: next,
    groups: { ...groups, colors: next.representatives.map((station) => next.colorOf[station]) },
  }
}
