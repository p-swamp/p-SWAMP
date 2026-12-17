/** Two samples further apart than this, in seconds, are not joined by a line
 *  (as on the Grid page), nor are two 2.5 sampling intervals apart when that is
 *  longer: something is missing between them. */
const GAP_S = 0.2

export function gapFor(samplingRate: number | null | undefined): number {
  return samplingRate ? Math.max(GAP_S, 2.5 / samplingRate) : GAP_S
}

/**
 * Adds samples to a chart's buffer, in place: the times, and one array per
 * channel.
 *
 * A history has no rows at all for an outage, so nothing in the samples says
 * that the line should stop: uPlot breaks a line at a null, not at a jump in
 * time. Where two samples are more than `gap` seconds apart, a row of nulls is
 * put between them, whether the jump is within a message or between two.
 */
export function appendSamples(
  buffer: { t: number[]; series: (number | null)[][] },
  t: (number | null)[],
  series: (number | null)[][],
  gap: number,
): void {
  t.forEach((time, i) => {
    const at = time ?? NaN
    const previous = buffer.t[buffer.t.length - 1]
    if (previous !== undefined && at - previous > gap) {
      buffer.t.push((previous + at) / 2)
      buffer.series.forEach((values) => values.push(null))
    }
    buffer.t.push(at)
    buffer.series.forEach((values, channel) => values.push(series[channel]?.[i] ?? null))
  })
}
