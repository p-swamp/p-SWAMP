import { useId, useMemo } from 'react'

import { PLOT_BACKGROUND, TRACE_COLOR } from '../palette'
import { modeColor } from './modeColor'
import type { OscillationMode } from './useOscillationsSocket'

const VIEW = 300
const CENTER = VIEW / 2
const RADIUS = VIEW / 2 - 40
const GRID_COLOR = '#808080'
/** Arrows shorter than this (of the largest) are left unlabelled: their
 *  labels would pile up in the middle. */
const MIN_LABELLED = 0.15

/**
 * One mode's shape on a polar dial: an arrow per station, its length the mode's
 * relative magnitude there (largest 1) and its angle the phase. Stations that
 * swing against each other point opposite ways. A station where the mode was
 * never estimated has no arrow.
 *
 * In the mode's colour, unless `colorOf` colours each station (the oscillation
 * dashboard: by coherent group). Labels can be left out: with forty stations
 * they cover the arrows they name.
 */
export function ModeShapeDial({
  mode,
  stations,
  colorOf,
  showLabels = true,
}: {
  mode: OscillationMode
  stations: string[]
  colorOf?: (station: string) => string
  showLabels?: boolean
}) {
  // Marker ids are document-wide: keep this dial's apart from any other's.
  const markerPrefix = useId()
  const arrows = useMemo(
    () =>
      stations.flatMap((station, i) => {
        const mag = mode.shape_magnitude[i]
        const ang = mode.shape_angle_deg[i]
        if (mag == null || ang == null) return []
        const theta = (ang * Math.PI) / 180
        const r = Math.min(mag, 1) * RADIUS
        // SVG y grows downward: the sine is negated for anticlockwise angles.
        const at = (radius: number) => ({
          x: CENTER + radius * Math.cos(theta),
          y: CENTER - radius * Math.sin(theta),
        })
        const color = colorOf?.(station) ?? modeColor(mode.id)
        return [{ station, mag, ang, tip: at(r), label: at(r + 6), theta, color }]
      }),
    [mode, stations, colorOf],
  )
  const colors = [...new Set(arrows.map((a) => a.color))]
  const markerOf = (color: string) => `${markerPrefix}-head-${colors.indexOf(color)}`

  return (
    <svg
      viewBox={`0 0 ${VIEW} ${VIEW}`}
      style={{ background: PLOT_BACKGROUND }}
      className="mx-auto w-full max-w-[360px] rounded-sm"
      role="img"
      aria-label={`Mode shape of mode ${mode.id}`}
    >
      <defs>
        {/* One marker per colour: a marker cannot take its line's stroke in
            every browser. */}
        {colors.map((color) => (
          <marker
            key={color}
            id={markerOf(color)}
            viewBox="0 0 10 10"
            refX="9"
            refY="5"
            markerWidth="5"
            markerHeight="5"
            orient="auto-start-reverse"
          >
            <path d="M 0 0 L 10 5 L 0 10" fill="none" stroke={color} strokeWidth="2" />
          </marker>
        ))}
      </defs>
      {[0.25, 0.5, 0.75, 1].map((f) => (
        <circle
          key={f}
          cx={CENTER}
          cy={CENTER}
          r={RADIUS * f}
          fill="none"
          stroke={GRID_COLOR}
          strokeWidth={0.75}
        />
      ))}
      {[0, 45, 90, 135].map((deg) => {
        const t = (deg * Math.PI) / 180
        return (
          <line
            key={deg}
            x1={CENTER - RADIUS * Math.cos(t)}
            y1={CENTER + RADIUS * Math.sin(t)}
            x2={CENTER + RADIUS * Math.cos(t)}
            y2={CENTER - RADIUS * Math.sin(t)}
            stroke={GRID_COLOR}
            strokeWidth={0.75}
          />
        )
      })}
      {arrows.map((a) => (
        <g key={a.station}>
          <title>{`${a.station}: ${a.mag.toFixed(2)} at ${a.ang.toFixed(0)}°`}</title>
          <line
            x1={CENTER}
            y1={CENTER}
            x2={a.tip.x}
            y2={a.tip.y}
            stroke={a.color}
            strokeWidth={2}
            markerEnd={`url(#${markerOf(a.color)})`}
          />
          {showLabels && a.mag >= MIN_LABELLED && (
            <text
              x={a.label.x}
              y={a.label.y + 3}
              fill={TRACE_COLOR}
              fontSize={9}
              textAnchor={Math.cos(a.theta) >= 0 ? 'start' : 'end'}
            >
              {a.station}
            </text>
          )}
        </g>
      ))}
    </svg>
  )
}
