import { createContext, use } from 'react'

import type { ConnStatus } from '@/hooks/useServerSocket'

import type { MonitorTime } from '../monitorTime'

import type { PhasorsState } from './usePhasorsSocket'

export type PhasorsValue = {
  state: PhasorsState | null
  status: ConnStatus
  connected: boolean
  /** The time this data shows the grid at: the shell's (`useMonitorTime`). */
  time: MonitorTime
}

/**
 * The phasor socket, shared by the views that read it: the phasor dock (on
 * Overview, and coloured by island on the islanding dashboard), and the grid
 * view's voltage heat map.
 *
 * Split from the provider component so this module exports no component:
 * `react-refresh/only-export-components` is an error in this repo.
 */
export const PhasorsContext = createContext<PhasorsValue | null>(null)

export function usePhasorsData(): PhasorsValue {
  const value = use(PhasorsContext)
  if (value === null) {
    throw new Error('usePhasorsData must be used inside <PhasorsData>')
  }
  return value
}
