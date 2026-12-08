import { PLOT_BACKGROUND, TRACE_COLOR } from '../palette'
import { modeColor } from './modeColor'
import { MODE_MAP_VIEWS, type ModeMapView } from './modeMapView'
import type {
  OscillationEstimates,
  OscillationMode,
} from './useOscillationsSocket'

const W = 420
const MARGIN = { left: 30, right: 30, top: 8, bottom: 20 }
/** The frequencies drawn [Hz]: the electromechanical band the modules keep. */
const F_MIN = 0
const F_MAX = 2
const F_TICKS = [0, 0.5, 1, 1.5, 2]
/** The damping drawn [%]. An estimate outside is drawn at the edge: a window
 *  spanning a load step gives modes damped far below zero, which would
 *  otherwise squash everything that matters into a sliver. */
const D_MIN = -5
const D_MAX = 20
const D_TICKS = [0, 5, 10, 15, 20]
/** The real part drawn [1/s]: about what D_MIN..D_MAX give up to F_MAX. */
const S_MIN = -2.5
const S_MAX = 0.5
const S_TICKS = [-2.5, -2, -1.5, -1, -0.5, 0, 0.5]
const GRID_COLOR = '#808080'
const EMERGENCY_COLOR = '#ff5050'
const ALERT_COLOR = '#ffc850'
const NOISE_COLOR = TRACE_COLOR

const clamp = (v: number, lo: number, hi: number) =>
  Math.min(Math.max(v, lo), hi)

/** The real part σ [1/s] of the eigenvalue with damped frequency f [Hz] and
 *  damping ratio ζ = −σ/|λ| (as `n4sid` defines it). */
function realPart(f: number, ratio: number): number {
  const z = clamp(ratio, -0.99, 0.99)
  return (-z * 2 * Math.PI * f) / Math.sqrt(1 - z * z)
}

/**
 * The bank's modes over the N4SID estimates of its horizon, in one of three
 * views:
 *
 * - **damping**: damping against frequency, the alarm thresholds as
 *   horizontal lines;
 * - **complex**: the eigenvalues in the complex plane, frequency [Hz] up and
 *   the real part [1/s] across; the thresholds are rays from the origin;
 * - **time**: frequency against the time each estimate's window ended, the
 *   estimates coloured by the mode the bank put them in (grey: noise, or no
 *   labels from the bank).
 *
 * In the first two the estimates fade with age; each mode is drawn in its own
 * colour, hollow when dormant, with a dashed ring when tentative.
 *
 * Hand-drawn SVG, as the phasor dial is: a few hundred dots once a second.
 */
export function ModeMap({
  view = 'damping',
  modes,
  estimates,
  horizon,
  dampingAlert,
  dampingEmergency,
  selectedId = null,
  onSelect,
  height = 240,
}: {
  view?: ModeMapView
  modes: OscillationMode[]
  estimates: OscillationEstimates
  horizon: number
  dampingAlert: number
  dampingEmergency: number
  selectedId?: number | null
  onSelect?: (id: number) => void
  /** Height in view units; the width is fixed, so this sets the aspect. */
  height?: number
}) {
  const H = height
  const left = MARGIN.left
  const right = W - MARGIN.right
  const top = MARGIN.top
  const bottom = H - MARGIN.bottom
  const plotW = right - left
  const plotH = bottom - top
  const newest = estimates.t.length ? estimates.t[estimates.t.length - 1] : 0
  /** Labels from the bank, when it sends them: the mode id of each estimate,
   *  -1 for noise. */
  const labels = (estimates as { mode_id?: (number | null)[] }).mode_id

  // Scales: [0, 1] across and up, then to view units.
  const sx = (u: number) => left + clamp(u, 0, 1) * plotW
  const sy = (v: number) => bottom - clamp(v, 0, 1) * plotH
  const uF = (f: number) => (f - F_MIN) / (F_MAX - F_MIN)
  const uD = (ratio: number) => (ratio * 100 - D_MIN) / (D_MAX - D_MIN)
  const uS = (s: number) => (s - S_MIN) / (S_MAX - S_MIN)
  const uT = (t: number) =>
    horizon > 0 ? (t - (newest - horizon)) / horizon : 1

  /** A point (f, ζ, t) in view units. */
  const at = (f: number, ratio: number, t: number): [number, number] => {
    switch (view) {
      case 'damping':
        return [sx(uF(f)), sy(uD(ratio))]
      case 'complex':
        return [sx(uS(realPart(f, ratio))), sy(uF(f))]
      default:
        return [sx(uT(t)), sy(uF(f))]
    }
  }

  // Grid lines and tick labels.
  const xTicks: { x: number; label: string; strong?: boolean }[] =
    view === 'damping'
      ? F_TICKS.map((f) => ({
          x: sx(uF(f)),
          label: f === F_MAX ? `${f} Hz` : `${f}`,
        }))
      : view === 'complex'
        ? S_TICKS.map((s) => ({
            x: sx(uS(s)),
            label: s === S_MAX ? `${s} 1/s` : `${s}`,
            strong: s === 0,
          }))
        : tickSeconds(horizon).map((ago) => ({
            x: sx(uT(newest - ago)),
            label: ago === 0 ? '0 s' : `−${ago}`,
          }))
  const yTicks: { y: number; label: string; strong?: boolean }[] =
    view === 'damping'
      ? D_TICKS.map((d) => ({
          y: sy(uD(d / 100)),
          label: d === D_MAX ? `${d}%` : `${d}`,
          strong: d === 0,
        }))
      : F_TICKS.map((f) => ({
          y: sy(uF(f)),
          label: f === F_MAX ? `${f} Hz` : `${f}`,
        }))

  const thresholds = [
    { ratio: dampingEmergency, color: EMERGENCY_COLOR },
    { ratio: dampingAlert, color: ALERT_COLOR },
  ]

  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      style={{ background: PLOT_BACKGROUND }}
      className="w-full rounded-sm"
      role="img"
      aria-label={MODE_MAP_VIEWS.find((v) => v.value === view)?.label}
    >
      <defs>
        <clipPath id="mode-map-plot">
          <rect x={left} y={top} width={plotW} height={plotH} />
        </clipPath>
      </defs>

      {/* Where an excited mode is an Emergency: below the emergency damping. */}
      {view === 'damping' && (
        <rect
          x={left}
          y={sy(uD(dampingEmergency))}
          width={plotW}
          height={bottom - sy(uD(dampingEmergency))}
          fill={EMERGENCY_COLOR}
          opacity={0.1}
        />
      )}
      {view === 'complex' && (
        <polygon
          clipPath="url(#mode-map-plot)"
          points={[
            [sx(uS(0)), sy(uF(0))],
            ray(dampingEmergency),
            [right, top],
            [right, bottom],
          ]
            .map(([x, y]) => `${x},${y}`)
            .join(' ')}
          fill={EMERGENCY_COLOR}
          opacity={0.1}
        />
      )}

      {xTicks.map(({ x, label, strong }) => (
        <g key={`x${label}`}>
          <line
            x1={x}
            x2={x}
            y1={top}
            y2={bottom}
            stroke={GRID_COLOR}
            strokeWidth={0.5}
            opacity={strong ? 1 : 0.5}
          />
          <text
            x={x}
            y={H - 6}
            fill={TRACE_COLOR}
            fontSize={9}
            textAnchor="middle"
          >
            {label}
          </text>
        </g>
      ))}
      {yTicks.map(({ y, label, strong }) => (
        <g key={`y${label}`}>
          <line
            x1={left}
            x2={right}
            y1={y}
            y2={y}
            stroke={GRID_COLOR}
            strokeWidth={0.5}
            opacity={strong ? 1 : 0.5}
          />
          <text
            x={left - 4}
            y={y + 3}
            fill={TRACE_COLOR}
            fontSize={9}
            textAnchor="end"
          >
            {label}
          </text>
        </g>
      ))}

      {view === 'damping' &&
        thresholds.map(({ ratio, color }) => (
          <g key={ratio}>
            <line
              x1={left}
              x2={right}
              y1={sy(uD(ratio))}
              y2={sy(uD(ratio))}
              stroke={color}
              strokeWidth={1}
              strokeDasharray="4 3"
            />
            <text x={right + 3} y={sy(uD(ratio)) + 3} fill={color} fontSize={9}>
              {`${+(ratio * 100).toFixed(1)}%`}
            </text>
          </g>
        ))}
      {view === 'complex' &&
        thresholds.map(({ ratio, color }) => {
          const [x2, y2] = ray(ratio)
          return (
            <g key={ratio}>
              <line
                clipPath="url(#mode-map-plot)"
                x1={sx(uS(0))}
                y1={sy(uF(0))}
                x2={x2}
                y2={y2}
                stroke={color}
                strokeWidth={1}
                strokeDasharray="4 3"
              />
              <text
                x={x2}
                y={top - 1 + 8}
                dx={-3}
                fill={color}
                fontSize={9}
                textAnchor="end"
              >
                {`${+(ratio * 100).toFixed(1)}%`}
              </text>
            </g>
          )
        })}

      <g>
        {estimates.t.map((t, i) => {
          const [cx, cy] = at(
            estimates.frequency_hz[i],
            estimates.damping[i],
            t,
          )
          if (view === 'time') {
            const id = labels?.[i]
            const clustered = id != null && id >= 0
            return (
              <circle
                key={i}
                cx={cx}
                cy={cy}
                r={clustered ? 2.2 : 1.6}
                fill={clustered ? modeColor(id) : NOISE_COLOR}
                opacity={clustered ? 0.9 : 0.35}
              />
            )
          }
          const age = horizon > 0 ? Math.min((newest - t) / horizon, 1) : 0
          return (
            <circle
              key={i}
              cx={cx}
              cy={cy}
              r={1.8}
              fill={TRACE_COLOR}
              opacity={0.15 + 0.55 * (1 - age)}
            />
          )
        })}
      </g>

      {modes.map((m) => {
        if (m.damping == null) return null
        const color = modeColor(m.id)
        // On the time axis a mode sits where it was last found: now, unless
        // it is dormant.
        const [cx, cy] = at(m.frequency_hz, m.damping, m.last_seen)
        return (
          <g
            key={m.id}
            onClick={onSelect ? () => onSelect(m.id) : undefined}
            style={onSelect ? { cursor: 'pointer' } : undefined}
            opacity={m.active ? 1 : 0.6}
          >
            <title>
              {`Mode ${m.id}: ${m.frequency_hz.toFixed(3)} Hz, ` +
                `${(m.damping * 100).toFixed(1)} % damping` +
                (m.tentative ? ', tentative' : '') +
                (m.active ? '' : ', dormant')}
            </title>
            {/* A hit target larger than the mark. */}
            <circle cx={cx} cy={cy} r={12} fill="transparent" />
            {m.id === selectedId && (
              <circle
                cx={cx}
                cy={cy}
                r={10}
                fill="none"
                stroke="#ffffff"
                strokeWidth={1.5}
              />
            )}
            <circle
              cx={cx}
              cy={cy}
              r={6}
              fill={m.active ? color : PLOT_BACKGROUND}
              stroke={m.active ? PLOT_BACKGROUND : color}
              strokeWidth={2}
              strokeDasharray={m.tentative ? '3 2' : undefined}
            />
            <text
              x={cx + 9}
              y={cy - 7}
              fill="#ffffff"
              fontSize={10}
              fontWeight={600}
            >
              {m.id}
            </text>
          </g>
        )
      })}
    </svg>
  )

  /** The end of the constant-damping ray from the origin, at F_MAX. */
  function ray(ratio: number): [number, number] {
    return [sx(uS(realPart(F_MAX, ratio))), sy(uF(F_MAX))]
  }
}

/** Seconds-ago ticks over a horizon: about five, at a round step. */
function tickSeconds(horizon: number): number[] {
  if (!(horizon > 0)) return [0]
  const step =
    [5, 10, 15, 20, 30, 60, 120, 300, 600].find((s) => horizon / s <= 6) ??
    Math.ceil(horizon / 5)
  const ticks: number[] = []
  for (let ago = 0; ago <= horizon + 1e-9; ago += step) ticks.push(ago)
  return ticks
}
