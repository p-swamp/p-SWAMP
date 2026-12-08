import {
  type Camera2D,
  type Camera3D,
  focalLength,
  type Projector,
  projector2D,
  projector3D,
  rightOf,
} from './camera'
import { buildFieldMesh, type FieldKind, FIELDS } from './field'
import { type BranchStyle, createGlPainter } from './glPainter'
import type { MapOverlay, OverlayArrow } from './mapOverlay'
import type { SavedView } from './savedView'
import type { Scene, SceneBranch } from './scene'

/** The Qt grid view's layers. The first four are its "Base layers", on by
 *  default there too; `overlay` is what the active dashboard paints over them
 *  (`MapOverlay`), and `outages` the Qt "Line outages" layer. */
export type GridLayers = {
  countries: boolean
  lines: boolean
  buses: boolean
  busNames: boolean
  overlay: boolean
  outages: boolean
}

export type GridViewMode = '3d' | '2d'

/** What changes while the page is open. Everything else is the scene. */
export type GridViewData = {
  /** Island index per station. A station not listed is in the main system. */
  islandOf: Map<string, number>
  /** Mean frequency of each island, in Hz, by island index. */
  islandFreq: Map<number, number>
  /** Names of the branches carrying no current: the ones that have tripped,
   *  and the ones a trip has left with nothing to carry. */
  disconnected: Set<string>
}

export type Hover = { station: string; x: number; y: number } | null

/** Where the cameras start, and who is told when the user moves them. */
export type ViewMemory = {
  /** Cameras to open at instead of the fitted ones: a view saved earlier. */
  initial?: SavedView
  /** Called when the user has finished moving a camera (a drag ends, a burst
   *  of scrolling stops) and when the view is reset, with only the cameras the
   *  user has moved. Not on every pointer move. */
  onChange?: (view: SavedView) => void
  /** Called when a focus starts or ends: the view shows a way back while one
   *  is on. */
  onFocusChange?: (focused: boolean) => void
}

export type GridRenderer = {
  setData(data: GridViewData): void
  /** The active dashboard's overlay, or null for the base grid alone. */
  setOverlay(overlay: MapOverlay | null): void
  /** Each station's present frequency in Hz, or null when no stream supplies
   *  one. Cheap to call at the stream's rate: it redraws only if a bus moves. */
  setFrequencies(frequencies: Map<string, number> | null): void
  /** Each station's present voltage magnitude, per unit of its nominal. */
  setVoltages(voltages: Map<string, number> | null): void
  /**
   * Spread a quantity over the grid, or stop doing so. Flat it is the Qt heat
   * map; in 3D it is a surface through the buses, each of which then rides at
   * its *own* value rather than at its island's mean. `relief` scales how far —
   * the Qt layers' height slider — and 0 leaves the surface flat.
   */
  setField(field: FieldKind | null, relief: number): void
  setLayers(layers: GridLayers): void
  setMode(mode: GridViewMode): void
  /** Back to the opening view of the current mode. Ends a focus. */
  resetView(): void
  /** Fly the camera to fit these stations, once per `key`. */
  focus(key: string, stations: string[]): void
  /** Fly back to where the camera was before the focus. */
  unfocus(): void
  destroy(): void
}

// --- the Qt view's own numbers ---------------------------------------------

/**
 * `GridBasePlot3DLayers.center_camera_position`, plus the widget's default
 * field of view: the same tilt, from the same side, through the same lens.
 *
 * What is not copied is where the camera stands. Qt puts it 40 units from the
 * middle of the buses, which suits a maximised window; this view is a panel
 * whose shape changes when a dock opens beside or beneath it. So the opening
 * view is *fitted*: as close as shows the whole map, and aimed so the map sits
 * in the middle of what is left after the margins below.
 */
const OPENING_VIEW = { elevation: 25, azimuth: -90, fov: 60 }
/** Room kept clear around the fitted map, in pixels. The bottom is deeper
 *  because the legend is laid over that corner; the top, because a bus name is
 *  drawn above its bus and an island running fast rises above where it was
 *  fitted. */
const FIT_MARGIN = { left: 28, right: 28, top: 36, bottom: 58 }

/** `z0` in the Qt layers: the network floats this far above the map, and each
 *  bus stands on a stem down to it. */
const NETWORK_Z = 1
/** `IslandingAlarmView.update_plots`: `node_z = (mean frequency - 50) * 5 + 1`.
 *  An island running fast rises off the map; one running slow sinks. */
const NOMINAL_HZ = 50
const LIFT_PER_HZ = 5
/** The furthest a field may carry a bus from the network plane. A reconnection
 *  swings frequency by a hertz and more for a second or two; uncapped, that is
 *  a spike several times the height of the map it stands on. */
const MAX_FIELD_LIFT = 2.5
/**
 * What a branch is drawn in. The base colours are the Qt layers' own, `gray`
 * in 3D and white in 2D; how they end up looking on screen — the 3D ones are
 * blended additively, as every Qt GL item is — is the painter's business.
 */
const LINE_3D = '#808080'
const LINE_2D = '#ffffff'
const DISCONNECTED = '#ff0000'
const NAME_3D = '#ffffff'
const NAME_2D = '#7f7f7f'
const FONT = '12px "Geist Variable", ui-sans-serif, system-ui, sans-serif'
/** The longest overlay arrow, as a share of the map's diagonal: long enough to
 *  read an angle from, short enough that neighbours' arrows rarely cross. */
const ARROW_SHARE = 0.06
/** The arrowhead's barbs, in pixels and degrees off the shaft. */
const ARROW_HEAD_PX = 7
const ARROW_HEAD_DEG = 28

// --- interaction, after GLViewWidget ----------------------------------------

const ORBIT_DEG_PER_PX = 0.4
const ZOOM_PER_WHEEL_UNIT = 0.0015
const DISTANCE_RANGE: [number, number] = [4, 300]
/** Never below the map: nothing is drawn on its underside. */
const ELEVATION_RANGE: [number, number] = [4, 90]
const HOVER_RADIUS_PX = 14
/** How long scrolling has to stop before a zoom counts as finished. */
const WHEEL_SETTLE_MS = 300
/** Share of the remaining height difference closed per frame. */
const EASING = 0.14
/** How long the camera takes to fly to a focus and back. */
const FLIGHT_MS = 700
/** A focus shows at least this share of the map's diagonal around its buses,
 *  so that one bus, or two close together, are not filled to the edges. */
const FOCUS_MIN_SHARE = 0.12

function clamp(value: number, [low, high]: [number, number]): number {
  return Math.min(high, Math.max(low, value))
}

/**
 * Runs the grid view: holds its state, moves its cameras, animates its buses.
 *
 * Deliberately not a React component. A drag is sixty camera updates a second
 * and an island lifting off the map is an animation, and neither has any
 * business in a render pass -- so this owns its canvases outright, and the
 * component beside it only hands over data when the server sends some. Nothing
 * here redraws unless something it draws has changed.
 *
 * What it does not do is draw the grid: each frame it works out where the
 * camera is, how high each bus rides and what each branch means, and hands
 * that to the WebGL painter (`glPainter.ts`). The two things GL has no way to
 * draw, the bus names and the ring round a hovered bus, it puts on a second,
 * 2D canvas laid over the picture — positioned by `camera.ts`, which projects
 * a point to the same pixel the GL camera does.
 *
 * @throws if the browser cannot provide WebGL.
 */
export function createGridRenderer(
  container: HTMLElement,
  scene: Scene,
  onHover: (hover: Hover) => void,
  memory: ViewMemory = {},
): GridRenderer {
  const painter = createGlPainter(scene, buildFieldMesh(scene))

  const canvas = painter.canvas
  const overlay = document.createElement('canvas')
  for (const layer of [canvas, overlay]) {
    layer.style.cssText = 'position:absolute;inset:0;display:block;width:100%;height:100%'
    container.append(layer)
  }
  canvas.setAttribute('role', 'img')
  canvas.setAttribute('aria-label', 'The grid in the CIM graph')
  overlay.style.pointerEvents = 'none'
  overlay.setAttribute('aria-hidden', 'true')
  const context = overlay.getContext('2d')
  if (!context) throw new Error('2D canvas is not available')
  const ctx = context

  let width = 0
  let height = 0
  let mode: GridViewMode = '3d'
  let layers: GridLayers = {
    countries: true,
    lines: true,
    buses: true,
    busNames: true,
    overlay: true,
    outages: true,
  }
  let data: GridViewData = {
    islandOf: new Map(),
    islandFreq: new Map(),
    disconnected: new Set(),
  }

  // Cameras are created on the first draw, once the canvas has a size to fit,
  // unless a saved view says where they were left.
  let camera3D: Camera3D | null = memory.initial?.camera3D
    ? structuredClone(memory.initial.camera3D)
    : null
  let camera2D: Camera2D | null = memory.initial?.camera2D
    ? structuredClone(memory.initial.camera2D)
    : null
  // Until the pointer has moved a camera it is still the opening view, and is
  // refitted when the canvas changes size; after that it is the user's. A
  // restored camera was the user's.
  let moved3D = camera3D !== null
  let moved2D = camera2D !== null
  let wheelTimer = 0
  let dragMoved = false

  /** Tell `memory.onChange` where the cameras the user has moved are now. */
  function remember(): void {
    memory.onChange?.({
      camera3D: moved3D && camera3D ? structuredClone(camera3D) : null,
      camera2D: moved2D && camera2D ? structuredClone(camera2D) : null,
    })
  }

  const nBuses = scene.buses.length
  const islandOfBus = new Int16Array(nBuses)
  // NaN where the measurement stream has nothing for a station.
  const liveFrequency = new Float32Array(nBuses).fill(NaN)
  const liveVoltage = new Float32Array(nBuses).fill(NaN)
  const height3D = new Float32Array(nBuses).fill(NETWORK_Z)
  const targetHeight = new Float32Array(nBuses).fill(NETWORK_Z)
  // Where each bus landed on screen in the last frame, for hit-testing a hover.
  const busScreen = new Float32Array(nBuses * 2).fill(NaN)

  // The quantity spread over the grid, if any.
  let field: FieldKind | null = null
  let relief = 1
  // The field is recomputed on the next draw, not on every sample.
  let fieldStale = true
  // The field at each bus, as a share of its limit: what it is coloured by.
  const levels = new Float32Array(nBuses)
  // Which group and colour each branch is in changes rarely; the painter is
  // told on the next draw after it has.
  let stylesStale = true
  // Where the surface's corner anchors ride: at "no deviation".
  let anchorHeight = NETWORK_Z
  // The overlay, per bus and per branch: what colours a branch.
  const busColor: (string | null)[] = new Array<string | null>(scene.buses.length).fill(null)
  const busEmphasis = new Float32Array(scene.buses.length)
  let branchColors = new Map<string, string>()
  const busArrow: (OverlayArrow | null)[] = new Array<OverlayArrow | null>(scene.buses.length).fill(null)
  const tip: [number, number] = [0, 0]
  let frame = 0
  let hovered = -1
  const point: [number, number] = [0, 0]

  // --- cameras --------------------------------------------------------------

  // What an opening view has to show: the coastlines on the map plane, and the
  // buses above it. Flat `[x, y, z, …]`.
  const fitPoints = new Float32Array(
    [
      ...scene.outlines.flatMap((ring) =>
        Array.from({ length: ring.length / 2 }, (_, i) => [ring[2 * i], ring[2 * i + 1], 0]),
      ),
      ...scene.buses.map((bus) => [bus.x, bus.y, NETWORK_Z]),
    ].flat(),
  )

  // The diagonal of what the opening view fits, in world units: the map, not
  // only the buses, which on a small grid are a few kilometres apart. Overlay
  // arrows and a focus's least extent are sized by it.
  const mapDiagonal = (() => {
    let [minX, minY, maxX, maxY] = [Infinity, Infinity, -Infinity, -Infinity]
    for (let i = 0; i < fitPoints.length; i += 3) {
      minX = Math.min(minX, fitPoints[i])
      maxX = Math.max(maxX, fitPoints[i])
      minY = Math.min(minY, fitPoints[i + 1])
      maxY = Math.max(maxY, fitPoints[i + 1])
    }
    return Math.hypot(maxX - minX, maxY - minY)
  })()
  const arrowLength = ARROW_SHARE * mapDiagonal

  /** Screen bounds of `points` (flat `[x, y, z, …]`), `[left, top, right,
   *  bottom]`, or null if any of them is behind the camera. */
  function projectedBounds(
    project: Projector,
    points: Float32Array = fitPoints,
  ): [number, number, number, number] | null {
    const bounds: [number, number, number, number] = [Infinity, Infinity, -Infinity, -Infinity]
    for (let i = 0; i < points.length; i += 3) {
      if (!project(points[i], points[i + 1], points[i + 2], point)) return null
      bounds[0] = Math.min(bounds[0], point[0])
      bounds[1] = Math.min(bounds[1], point[1])
      bounds[2] = Math.max(bounds[2], point[0])
      bounds[3] = Math.max(bounds[3], point[1])
    }
    return bounds
  }

  function openingCamera3D(): Camera3D {
    const { minX, maxX, minY, maxY } = scene.bounds
    return fitCamera3D(fitPoints, {
      ...OPENING_VIEW,
      center: [(minX + maxX) / 2, (minY + maxY) / 2, 0],
      distance: DISTANCE_RANGE[1],
    })
  }

  /** `start`, moved and aimed so that `points` fill the view inside the
   *  margins, its angles kept. */
  function fitCamera3D(points: Float32Array, start: Camera3D): Camera3D {
    const camera: Camera3D = { ...start, center: [...start.center] }
    const inner = {
      left: FIT_MARGIN.left,
      top: FIT_MARGIN.top,
      right: width - FIT_MARGIN.right,
      bottom: height - FIT_MARGIN.bottom,
    }
    const fitsFrom = (distance: number): boolean => {
      camera.distance = distance
      const bounds = projectedBounds(projector3D(camera, width, height), points)
      return (
        bounds !== null &&
        bounds[0] >= inner.left &&
        bounds[1] >= inner.top &&
        bounds[2] <= inner.right &&
        bounds[3] <= inner.bottom
      )
    }
    const closestThatFits = (): number => {
      // The further away, the smaller the map, so "fits" has a single threshold.
      let [near, far] = DISTANCE_RANGE
      for (let i = 0; i < 20; i++) {
        const middle = (near + far) / 2
        if (fitsFrom(middle)) far = middle
        else near = middle
      }
      return far
    }

    // Distance and aim depend on each other — a tilted map does not stay
    // centred as the camera closes in — so alternate between them. A few
    // rounds settle it; it is not worth solving exactly.
    const tilt = Math.sin((camera.elevation * Math.PI) / 180)
    for (let round = 0; round < 6; round++) {
      camera.distance = closestThatFits()
      const bounds = projectedBounds(projector3D(camera, width, height), points)
      if (!bounds) break
      const perPixel = camera.distance / focalLength(camera, width)
      const offCentreX = (bounds[0] + bounds[2]) / 2 - (inner.left + inner.right) / 2
      const offCentreY = (bounds[1] + bounds[3]) / 2 - (inner.top + inner.bottom) / 2
      // Aiming further east slides the map west on screen; aiming further
      // south slides it up.
      camera.center[0] += offCentreX * perPixel
      camera.center[1] -= (offCentreY * perPixel) / tilt
    }
    camera.distance = closestThatFits()
    return camera
  }

  function openingCamera2D(): Camera2D {
    return fitCamera2D(fitPoints)
  }

  /** The 2D camera that fits `points` inside the margins. */
  function fitCamera2D(points: Float32Array): Camera2D {
    let [minX, minY, maxX, maxY] = [Infinity, Infinity, -Infinity, -Infinity]
    for (let i = 0; i < points.length; i += 3) {
      minX = Math.min(minX, points[i])
      maxX = Math.max(maxX, points[i])
      minY = Math.min(minY, points[i + 1])
      maxY = Math.max(maxY, points[i + 1])
    }
    const innerWidth = width - FIT_MARGIN.left - FIT_MARGIN.right
    const innerHeight = height - FIT_MARGIN.top - FIT_MARGIN.bottom
    const scale = Math.max(
      1,
      Math.min(2000, innerWidth / (maxX - minX), innerHeight / (maxY - minY)),
    )
    // The map's centre goes to the centre of what the margins leave, which is
    // not the centre of the canvas.
    return {
      center: [
        (minX + maxX) / 2 - (FIT_MARGIN.left - FIT_MARGIN.right) / 2 / scale,
        (minY + maxY) / 2 + (FIT_MARGIN.top - FIT_MARGIN.bottom) / 2 / scale,
      ],
      scale,
    }
  }

  // --- focus ----------------------------------------------------------------

  // The cameras from before the focus, while one is on; null otherwise.
  let beforeFocus: {
    camera3D: Camera3D | null
    camera2D: Camera2D | null
    moved3D: boolean
    moved2D: boolean
  } | null = null
  let focusKey: string | null = null
  // Asked for before the canvas had a size to fit to: applied on first draw.
  let pendingFocus: string[] | null = null
  let flight: {
    start: number
    from3D: Camera3D | null
    to3D: Camera3D | null
    from2D: Camera2D | null
    to2D: Camera2D | null
  } | null = null

  /** Points framing `stations`, padded to a minimum extent around them, and
   *  the middle of them on the network plane. */
  function focusPoints(
    stations: string[],
  ): { points: Float32Array; center: [number, number, number] } | null {
    const indices = stations
      .map((station) => scene.busIndex.get(station.trim()))
      .filter((index): index is number => index !== undefined)
    if (indices.length === 0) return null
    const xs = indices.map((i) => scene.buses[i].x)
    const ys = indices.map((i) => scene.buses[i].y)
    const cx = (Math.min(...xs) + Math.max(...xs)) / 2
    const cy = (Math.min(...ys) + Math.max(...ys)) / 2
    const half = Math.max(
      (Math.max(...xs) - Math.min(...xs)) / 2,
      (Math.max(...ys) - Math.min(...ys)) / 2,
      (FOCUS_MIN_SHARE * mapDiagonal) / 2,
    )
    const points: number[] = []
    for (const [dx, dy] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) {
      points.push(cx + dx * half, cy + dy * half, NETWORK_Z)
    }
    indices.forEach((i) => points.push(scene.buses[i].x, scene.buses[i].y, height3D[i]))
    return { points: new Float32Array(points), center: [cx, cy, NETWORK_Z] }
  }

  function startFocus(stations: string[]): void {
    const framed = focusPoints(stations)
    if (!framed) return
    camera3D ??= openingCamera3D()
    camera2D ??= openingCamera2D()
    if (!beforeFocus) {
      beforeFocus = {
        camera3D: moved3D ? structuredClone(camera3D) : null,
        camera2D: moved2D ? structuredClone(camera2D) : null,
        moved3D,
        moved2D,
      }
      memory.onFocusChange?.(true)
    }
    // Aimed at the focus to begin with: from the whole map's centre, close in,
    // the buses would be behind the camera and the fit would not find them.
    const { points, center } = framed
    fly(fitCamera3D(points, { ...camera3D, center }), fitCamera2D(points))
  }

  /** Animate both cameras to these; marks them the user's, so that a resize
   *  does not refit them. */
  function fly(to3D: Camera3D, to2D: Camera2D): void {
    flight = {
      start: performance.now(),
      from3D: camera3D ? structuredClone(camera3D) : null,
      to3D,
      from2D: camera2D ? structuredClone(camera2D) : null,
      to2D,
    }
    moved3D = true
    moved2D = true
    schedule()
  }

  /** Move the cameras along the flight. True while it is not over. */
  function stepFlight(now: number): boolean {
    if (!flight) return false
    const t = Math.min(1, (now - flight.start) / FLIGHT_MS)
    const k = t < 0.5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2
    const lerp = (a: number, b: number) => a + (b - a) * k
    const { from3D, to3D, from2D, to2D } = flight
    if (from3D && to3D) {
      // The short way round.
      const turn = ((((to3D.azimuth - from3D.azimuth) % 360) + 540) % 360) - 180
      camera3D = {
        ...to3D,
        center: [
          lerp(from3D.center[0], to3D.center[0]),
          lerp(from3D.center[1], to3D.center[1]),
          lerp(from3D.center[2], to3D.center[2]),
        ],
        distance: Math.exp(lerp(Math.log(from3D.distance), Math.log(to3D.distance))),
        elevation: lerp(from3D.elevation, to3D.elevation),
        azimuth: from3D.azimuth + turn * k,
      }
    } else if (to3D) camera3D = to3D
    if (from2D && to2D) {
      camera2D = {
        center: [lerp(from2D.center[0], to2D.center[0]), lerp(from2D.center[1], to2D.center[1])],
        scale: Math.exp(lerp(Math.log(from2D.scale), Math.log(to2D.scale))),
      }
    } else if (to2D) camera2D = to2D
    if (t >= 1) flight = null
    return flight !== null
  }

  function endFocus(): void {
    if (!beforeFocus) return
    beforeFocus = null
    memory.onFocusChange?.(false)
  }

  // --- drawing --------------------------------------------------------------

  /** Mean of the stations the stream has a frequency for; NaN if it has none. */
  function meanFrequency(): number {
    let sum = 0
    let count = 0
    for (let i = 0; i < nBuses; i++) {
      if (Number.isNaN(liveFrequency[i])) continue
      sum += liveFrequency[i]
      count++
    }
    return count ? sum / count : NaN
  }

  /** Recompute the field from the latest samples. */
  function refreshField(active: FieldKind): void {
    // What is coloured is not what lifts a bus. A frequency is coloured by how
    // far it is from the *mean of the grid*, which is what the Qt heat map
    // shows and what makes an island stand out whatever the system frequency
    // is doing; it is lifted by how far it is from nominal.
    const mean = meanFrequency()
    const limit = FIELDS[active].limit
    for (let i = 0; i < nBuses; i++) {
      const deviation = active === 'frequency' ? liveFrequency[i] - mean : liveVoltage[i] - 1
      levels[i] = deviation / limit
    }
    fieldStale = false
  }

  function branchStyle(branch: SceneBranch): BranchStyle {
    const color = branchColor(branch.from, branch.to, branch.name)
    if (layers.outages && data.disconnected.has(branch.name)) return { color, group: 'dead' }
    return { color, group: color === LINE_3D || color === LINE_2D ? 'plain' : 'island' }
  }

  function branchColor(from: number, to: number, name: string): string {
    if (layers.outages && data.disconnected.has(name)) return DISCONNECTED
    if (layers.overlay) {
      // The branch's own colour first; otherwise its buses', and between two
      // coloured buses the one with the higher emphasis.
      const own = branchColors.get(name.trim())
      if (own) return own
      const [a, b] = [busColor[from], busColor[to]]
      if (a && b) return busEmphasis[to] > busEmphasis[from] ? b : a
      if (a || b) return (a ?? b)!
    }
    return mode === '3d' ? LINE_3D : LINE_2D
  }

  function draw(): void {
    const dpr = window.devicePixelRatio || 1
    // Only the names and the hover ring are drawn here, over the GL picture.
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, width, height)
    if (width === 0 || height === 0) return

    const flat = mode === '2d'
    camera3D ??= openingCamera3D()
    camera2D ??= openingCamera2D()
    if (pendingFocus) {
      const stations = pendingFocus
      pendingFocus = null
      startFocus(stations)
      return
    }
    const project = flat
      ? projector2D(camera2D, width, height)
      : projector3D(camera3D, width, height)

    if (field && fieldStale) refreshField(field)

    if (stylesStale) {
      // Over a field the colours that mean something are painted, not added:
      // red added to blue reads as magenta.
      painter.setBranchStyles(scene.branches.map(branchStyle), flat, !field)
      stylesStale = false
    }
    painter.render({
      flat,
      camera3D,
      camera2D,
      width,
      height,
      show: layers,
      heights: height3D,
      anchorHeight,
      levels: field ? levels : null,
    })

    scene.buses.forEach((bus, i) => {
      const visible = project(bus.x, bus.y, height3D[i], point)
      busScreen[2 * i] = visible ? point[0] : NaN
      busScreen[2 * i + 1] = visible ? point[1] : NaN
    })

    if (layers.busNames) {
      ctx.font = FONT
      ctx.fillStyle = flat ? NAME_2D : NAME_3D
      ctx.textAlign = 'left'
      // The 3D text sits on its position, the 2D text hangs below it: the
      // anchors `GLTextItem` and `pg.TextItem(anchor=(0, 0))` give them.
      ctx.textBaseline = flat ? 'top' : 'alphabetic'
      scene.buses.forEach((bus, i) => {
        if (Number.isNaN(busScreen[2 * i])) return
        ctx.fillText(bus.name, busScreen[2 * i] + 2, busScreen[2 * i + 1] + (flat ? 2 : -2))
      })
    }

    if (layers.overlay) drawArrows(project)

    if (hovered >= 0 && !Number.isNaN(busScreen[2 * hovered])) {
      ctx.beginPath()
      ctx.arc(busScreen[2 * hovered], busScreen[2 * hovered + 1], 5, 0, 2 * Math.PI)
      ctx.strokeStyle = '#ffffff'
      ctx.lineWidth = 1.5
      ctx.stroke()
    }
  }

  /**
   * The overlay's arrows. On the 2D canvas rather than in GL: each is a line
   * between two projected points of the map plane at the bus's height, so in
   * 3D it lies flat and is foreshortened with the map, and its head is drawn
   * in screen space, the same size at any zoom.
   */
  function drawArrows(project: Projector): void {
    ctx.lineWidth = 2
    ctx.lineCap = 'round'
    scene.buses.forEach((bus, i) => {
      const arrow = busArrow[i]
      if (!arrow || Number.isNaN(busScreen[2 * i])) return
      const length = Math.min(1, Math.max(0, arrow.magnitude)) * arrowLength
      const angle = (arrow.angleDeg * Math.PI) / 180
      const x = bus.x + length * Math.cos(angle)
      const y = bus.y + length * Math.sin(angle)
      if (!project(x, y, height3D[i], tip)) return
      const [x0, y0] = [busScreen[2 * i], busScreen[2 * i + 1]]
      const shaft = Math.hypot(tip[0] - x0, tip[1] - y0)
      if (shaft < 1) return
      // The barbs point back along the shaft as it appears on screen.
      const back = Math.atan2(y0 - tip[1], x0 - tip[0])
      const barb = Math.min(ARROW_HEAD_PX, shaft * 0.4)
      const spread = (ARROW_HEAD_DEG * Math.PI) / 180
      ctx.strokeStyle = arrow.color
      ctx.beginPath()
      ctx.moveTo(x0, y0)
      ctx.lineTo(tip[0], tip[1])
      for (const side of [-1, 1]) {
        ctx.moveTo(tip[0], tip[1])
        ctx.lineTo(
          tip[0] + barb * Math.cos(back + side * spread),
          tip[1] + barb * Math.sin(back + side * spread),
        )
      }
      ctx.stroke()
    })
  }

  /** Move every bus part of the way to its target height. True while any of
   *  them still has somewhere to go. */
  function ease(): boolean {
    let moving = false
    for (let i = 0; i < nBuses; i++) {
      const gap = targetHeight[i] - height3D[i]
      if (Math.abs(gap) < 1e-3) {
        height3D[i] = targetHeight[i]
      } else {
        height3D[i] += gap * EASING
        moving = true
      }
    }
    return moving
  }

  function schedule(): void {
    if (frame) return
    frame = requestAnimationFrame((now) => {
      frame = 0
      const flying = stepFlight(now)
      const moving = mode === '3d' && ease()
      draw()
      if (moving || flying) schedule()
    })
  }

  /**
   * The frequency each island is drawn at: the mean over its stations right
   * now, which is what the Qt alarm view takes per sample. Where the stream has
   * nothing for an island, the mean the detector reported for it stands in --
   * an average over its analysis window, so it trails the stream by seconds.
   */
  function islandFrequencies(): Map<number, number> {
    const sum = new Map<number, number>()
    const count = new Map<number, number>()
    for (let i = 0; i < nBuses; i++) {
      if (Number.isNaN(liveFrequency[i])) continue
      const island = islandOfBus[i]
      sum.set(island, (sum.get(island) ?? 0) + liveFrequency[i])
      count.set(island, (count.get(island) ?? 0) + 1)
    }
    const frequencies = new Map(data.islandFreq)
    sum.forEach((total, island) => frequencies.set(island, total / count.get(island)!))
    return frequencies
  }

  /** Work out where every bus should be. True if any of them has to move. */
  function retarget(): boolean {
    scene.buses.forEach((bus, i) => {
      islandOfBus[i] = data.islandOf.get(bus.name) ?? 0
    })
    const frequencies = islandFrequencies()
    // With a field on, a bus rides at its own value, so that the surface
    // passes through the network instead of beside it — the Qt "Dynamic lines,
    // frequency" layer. Without one, at its island's mean, as before.
    const fieldLift = (value: number, reference: number): number => {
      if (!field || Number.isNaN(value)) return 0
      const lift = (value - reference) * FIELDS[field].liftPerUnit * relief
      return Math.max(-MAX_FIELD_LIFT, Math.min(MAX_FIELD_LIFT, lift))
    }
    anchorHeight =
      NETWORK_Z + (field === 'frequency' ? fieldLift(meanFrequency(), NOMINAL_HZ) : 0)

    let moved = false
    for (let i = 0; i < nBuses; i++) {
      if (field === 'frequency') {
        targetHeight[i] = NETWORK_Z + fieldLift(liveFrequency[i], NOMINAL_HZ)
      } else if (field === 'voltage') {
        targetHeight[i] = NETWORK_Z + fieldLift(liveVoltage[i], 1)
      } else {
        const frequency = frequencies.get(islandOfBus[i])
        targetHeight[i] =
          frequency !== undefined
            ? NETWORK_Z + (frequency - NOMINAL_HZ) * LIFT_PER_HZ
            : NETWORK_Z
      }
      if (Math.abs(targetHeight[i] - height3D[i]) >= 1e-3) moved = true
    }
    return moved
  }

  // --- pointer ---------------------------------------------------------------

  let dragging = false
  let panning = false
  let lastX = 0
  let lastY = 0

  function local(event: PointerEvent | WheelEvent): [number, number] {
    const box = canvas.getBoundingClientRect()
    return [event.clientX - box.left, event.clientY - box.top]
  }

  function onPointerDown(event: PointerEvent): void {
    dragging = true
    // GLViewWidget's bindings: the left button orbits, and the middle button or
    // Ctrl with the left one pans. Shift is accepted too, since a browser
    // claims Ctrl-click for itself on some platforms.
    panning = event.button !== 0 || event.ctrlKey || event.shiftKey || event.metaKey
    ;[lastX, lastY] = local(event)
    dragMoved = false
    // Taking hold of the view stops a flight where it is.
    flight = null
    canvas.setPointerCapture(event.pointerId)
    canvas.style.cursor = 'grabbing'
    setHover(-1)
  }

  function onPointerMove(event: PointerEvent): void {
    const [x, y] = local(event)
    if (!dragging) {
      hoverAt(x, y)
      return
    }
    const dx = x - lastX
    const dy = y - lastY
    lastX = x
    lastY = y
    dragMoved = true

    if (mode === '2d') {
      if (!camera2D) return
      moved2D = true
      camera2D.center[0] -= dx / camera2D.scale
      camera2D.center[1] += dy / camera2D.scale
    } else {
      if (!camera3D) return
      moved3D = true
      if (panning) {
        // World units per pixel at the point the camera looks at.
        const perPixel = camera3D.distance / focalLength(camera3D, width)
        const [rx, ry] = rightOf(camera3D)
        const az = (camera3D.azimuth * Math.PI) / 180
        // Dragging down pushes the view forward along the ground; the divisor
        // undoes the foreshortening of a tilted map, so it follows the pointer.
        const forward =
          (dy * perPixel) /
          Math.max(0.25, Math.sin((camera3D.elevation * Math.PI) / 180))
        camera3D.center[0] += -rx * dx * perPixel - Math.cos(az) * forward
        camera3D.center[1] += -ry * dx * perPixel - Math.sin(az) * forward
      } else {
        camera3D.azimuth -= dx * ORBIT_DEG_PER_PX
        camera3D.elevation = clamp(
          camera3D.elevation + dy * ORBIT_DEG_PER_PX,
          ELEVATION_RANGE,
        )
      }
    }
    schedule()
  }

  function onPointerUp(event: PointerEvent): void {
    if (dragging && dragMoved) remember()
    dragging = false
    if (canvas.hasPointerCapture(event.pointerId)) {
      canvas.releasePointerCapture(event.pointerId)
    }
    canvas.style.cursor = 'grab'
  }

  function onWheel(event: WheelEvent): void {
    // Without this the page scrolls under a view that is being zoomed.
    event.preventDefault()
    flight = null
    const factor = Math.exp(event.deltaY * ZOOM_PER_WHEEL_UNIT)
    if (mode === '2d') {
      if (!camera2D) return
      moved2D = true
      // Zoom about the pointer: the spot under it stays under it.
      const [x, y] = local(event)
      const worldX = camera2D.center[0] + (x - width / 2) / camera2D.scale
      const worldY = camera2D.center[1] - (y - height / 2) / camera2D.scale
      camera2D.scale = clamp(camera2D.scale / factor, [2, 2000])
      camera2D.center[0] = worldX - (x - width / 2) / camera2D.scale
      camera2D.center[1] = worldY + (y - height / 2) / camera2D.scale
    } else {
      if (!camera3D) return
      moved3D = true
      camera3D.distance = clamp(camera3D.distance * factor, DISTANCE_RANGE)
    }
    window.clearTimeout(wheelTimer)
    wheelTimer = window.setTimeout(remember, WHEEL_SETTLE_MS)
    schedule()
  }

  function setHover(index: number): void {
    if (index === hovered) return
    hovered = index
    onHover(
      index < 0
        ? null
        : {
            station: scene.buses[index].name,
            x: busScreen[2 * index],
            y: busScreen[2 * index + 1],
          },
    )
    schedule()
  }

  function hoverAt(x: number, y: number): void {
    let nearest = -1
    let best = HOVER_RADIUS_PX
    for (let i = 0; i < nBuses; i++) {
      const distance = Math.hypot(busScreen[2 * i] - x, busScreen[2 * i + 1] - y)
      if (distance < best) {
        best = distance
        nearest = i
      }
    }
    setHover(nearest)
  }

  function onPointerLeave(): void {
    if (!dragging) setHover(-1)
  }

  function resetView(): void {
    flight = null
    endFocus()
    if (mode === '2d') {
      camera2D = null
      moved2D = false
    } else {
      camera3D = null
      moved3D = false
    }
    remember()
    schedule()
  }

  // --- size -------------------------------------------------------------------

  const observer = new ResizeObserver(() => {
    const box = container.getBoundingClientRect()
    const dpr = window.devicePixelRatio || 1
    width = box.width
    height = box.height
    painter.resize(width, height, dpr)
    overlay.width = Math.round(width * dpr)
    overlay.height = Math.round(height * dpr)
    if (!moved3D) camera3D = null
    if (!moved2D) camera2D = null
    // Resizing a canvas clears it, so draw now rather than on the next frame:
    // a frame of blank canvas during a window resize reads as a flicker.
    cancelAnimationFrame(frame)
    frame = 0
    draw()
  })
  observer.observe(container)

  // A GL context can be taken away — the GPU resets, or the browser decides
  // there are too many. Claiming the event is what makes it come back; once it
  // has, three.js rebuilds its state and the picture only needs asking for.
  const onContextLost = (event: Event) => event.preventDefault()
  const onContextRestored = () => schedule()
  canvas.addEventListener('webglcontextlost', onContextLost)
  canvas.addEventListener('webglcontextrestored', onContextRestored)

  canvas.style.cursor = 'grab'
  // The browser must not turn a drag into a scroll or a pinch into a page zoom.
  canvas.style.touchAction = 'none'
  canvas.addEventListener('pointerdown', onPointerDown)
  canvas.addEventListener('pointermove', onPointerMove)
  canvas.addEventListener('pointerup', onPointerUp)
  canvas.addEventListener('pointercancel', onPointerUp)
  canvas.addEventListener('pointerleave', onPointerLeave)
  canvas.addEventListener('dblclick', resetView)
  // Not passive: the handler has to be able to cancel the scroll.
  canvas.addEventListener('wheel', onWheel, { passive: false })

  return {
    setData(next) {
      data = next
      stylesStale = true
      retarget()
      schedule()
    },
    setOverlay(next) {
      scene.buses.forEach((bus, i) => {
        const entry = next?.buses?.[bus.name.trim()]
        busColor[i] = entry?.color ?? null
        busEmphasis[i] = entry?.emphasis ?? 0
        busArrow[i] = entry?.arrow ?? null
      })
      branchColors = new Map(
        Object.entries(next?.branches ?? {}).flatMap(([name, branch]) =>
          branch.color ? [[name.trim(), branch.color] as const] : [],
        ),
      )
      stylesStale = true
      schedule()
    },
    setFrequencies(next) {
      scene.buses.forEach((bus, i) => {
        liveFrequency[i] = next?.get(bus.name) ?? NaN
      })
      // The stream ticks ten times a second and usually moves nothing visible;
      // a redraw is only owed when a bus has somewhere to go — or when the
      // samples are themselves what is drawn.
      const moved = retarget()
      if (field === 'frequency') {
        fieldStale = true
        schedule()
      } else if (moved && mode === '3d') schedule()
    },
    setVoltages(next) {
      scene.buses.forEach((bus, i) => {
        liveVoltage[i] = next?.get(bus.name) ?? NaN
      })
      if (field !== 'voltage') return
      retarget()
      fieldStale = true
      schedule()
    },
    setField(nextField, nextRelief) {
      field = nextField
      relief = nextRelief
      fieldStale = true
      stylesStale = true
      retarget()
      schedule()
    },
    setLayers(next) {
      layers = next
      stylesStale = true
      retarget()
      schedule()
    },
    setMode(next) {
      mode = next
      stylesStale = true
      // Heights are a 3D matter; arriving back in 3D they are already where
      // they belong rather than animating up from wherever they were left.
      height3D.set(targetHeight)
      schedule()
    },
    resetView,
    focus(key, stations) {
      if (key === focusKey) return
      focusKey = key
      if (width === 0 || height === 0) {
        pendingFocus = stations
        schedule()
      } else startFocus(stations)
    },
    unfocus() {
      if (!beforeFocus) return
      const back = beforeFocus
      endFocus()
      const to3D = back.camera3D ?? openingCamera3D()
      const to2D = back.camera2D ?? openingCamera2D()
      fly(to3D, to2D)
      // Back where it was: a camera that was the opening view is again.
      moved3D = back.moved3D
      moved2D = back.moved2D
      remember()
    },
    destroy() {
      observer.disconnect()
      cancelAnimationFrame(frame)
      window.clearTimeout(wheelTimer)
      canvas.removeEventListener('pointerdown', onPointerDown)
      canvas.removeEventListener('pointermove', onPointerMove)
      canvas.removeEventListener('pointerup', onPointerUp)
      canvas.removeEventListener('pointercancel', onPointerUp)
      canvas.removeEventListener('pointerleave', onPointerLeave)
      canvas.removeEventListener('dblclick', resetView)
      canvas.removeEventListener('wheel', onWheel)
      canvas.removeEventListener('webglcontextlost', onContextLost)
      canvas.removeEventListener('webglcontextrestored', onContextRestored)
      painter.dispose()
      canvas.remove()
      overlay.remove()
    },
  }
}
