import type { OscillationMode } from './useOscillationsSocket'

const SEVERITY: Record<OscillationMode['level'], number> = {
  Emergency: 2,
  Alert: 1,
  OK: 0,
}

/** The mode worth looking at when nobody has picked one: the most severe,
 *  then the most excited, of the active modes. */
export function mostRelevant(modes: OscillationMode[]): OscillationMode | undefined {
  return [...modes]
    .filter((m) => m.active)
    .sort(
      (a, b) =>
        SEVERITY[b.level] - SEVERITY[a.level] ||
        (b.excitation ?? 0) - (a.excitation ?? 0),
    )[0]
}
