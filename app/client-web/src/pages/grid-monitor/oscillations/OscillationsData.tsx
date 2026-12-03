import { type ReactNode, useMemo } from 'react'

import { OscillationsContext } from './oscillationsContext'
import { useOscillationsSocket } from './useOscillationsSocket'

/** Opens the oscillations socket once and shares it with the views beneath.
 *  Mounted by the oscillation dashboard, so the socket is open only while it
 *  shows. See `IslandingData` for why this is a provider. */
export function OscillationsData({ children }: { children: ReactNode }) {
  const { state, status, connected } = useOscillationsSocket()
  const value = useMemo(() => ({ state, status, connected }), [state, status, connected])
  return <OscillationsContext value={value}>{children}</OscillationsContext>
}
