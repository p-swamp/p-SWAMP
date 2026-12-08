import { createContext, use } from 'react'

import type { useOscillationsSocket } from './useOscillationsSocket'

export type OscillationsValue = ReturnType<typeof useOscillationsSocket>

/**
 * The oscillations socket, shared by the oscillation dashboard's docks: the
 * mode table and map, the mode shape, the traces by group and the map's
 * overlay all read one connection.
 *
 * Split from the provider component so this module exports no component:
 * `react-refresh/only-export-components` is an error in this repo.
 */
export const OscillationsContext = createContext<OscillationsValue | null>(null)

export function useOscillationsData(): OscillationsValue {
  const value = use(OscillationsContext)
  if (value === null) {
    throw new Error('useOscillationsData must be used inside <OscillationsData>')
  }
  return value
}
