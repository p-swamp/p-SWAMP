/**
 * The measurement a picker lists the stations of: the one chosen, or, when what
 * this browser reads now has none of it (it switched to a replay, or back), the
 * first there is. The choice itself is kept, so it holds again on the way back.
 */
export function activeMeasurement(chosen: string, measurements: string[]): string {
  return measurements.includes(chosen) ? chosen : (measurements[0] ?? chosen)
}
