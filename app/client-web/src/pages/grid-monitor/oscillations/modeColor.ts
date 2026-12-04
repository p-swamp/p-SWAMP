import { ISLAND_COLORS } from '../palette'

/** The island palette, chosen for the plots' dark teal, without its neutral
 *  first entry (which stands for the main system, the absence of an island). */
const MODE_COLORS = ISLAND_COLORS.slice(1)

/** A mode's colour, by its id: a mode keeps its colour for as long as the bank
 *  follows it, however the other modes come and go. */
export function modeColor(id: number): string {
  return MODE_COLORS[id % MODE_COLORS.length]
}
