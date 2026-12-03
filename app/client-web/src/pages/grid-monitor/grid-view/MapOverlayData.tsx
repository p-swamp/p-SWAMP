import { type ReactNode, useState } from 'react'

import { type MapOverlay, MapOverlayContext, SetMapOverlayContext } from './mapOverlay'

/**
 * Holds the overlay the active dashboard has published to the shared map.
 * Mounted by the shell, around both the map and the outlet the dashboards
 * render in.
 */
export function MapOverlayData({ children }: { children: ReactNode }) {
  const [overlay, setOverlay] = useState<MapOverlay | null>(null)
  return (
    <SetMapOverlayContext value={setOverlay}>
      <MapOverlayContext value={overlay}>{children}</MapOverlayContext>
    </SetMapOverlayContext>
  )
}
