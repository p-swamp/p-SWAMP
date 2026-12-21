/**
 * The time window chart's x range, for the range uPlot proposes.
 *
 * The window's whole length (`span`, seconds) back from the newest sample, so a
 * window still filling grows in from the right on a steady axis rather than
 * stretching from its first sample to its last.
 *
 * uPlot asks for every range through one function, whoever set it, and only its
 * own proposal is replaced: from the first sample to the last, or, when those
 * are one instant (a replay paused on its first frame), to a thousand days past
 * it. Any other range is one the viewer dragged, or the one already shown, and
 * is kept.
 */
export function xRange(t: ArrayLike<number>, span: number | null, min: number, max: number): [number, number] {
  const first = t[0]
  const newest = t[t.length - 1]
  const proposed = t.length > 0 && min === first && (max === newest || first === newest)
  return span && proposed ? [newest - span, newest] : [min, max]
}
