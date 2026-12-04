/** What the mode map plots against what. */
export type ModeMapView = 'damping' | 'complex' | 'time'

export const MODE_MAP_VIEWS: { value: ModeMapView; label: string }[] = [
  { value: 'damping', label: 'Damping vs. frequency' },
  { value: 'complex', label: 'Complex plane' },
  { value: 'time', label: 'Frequency vs. time' },
]
