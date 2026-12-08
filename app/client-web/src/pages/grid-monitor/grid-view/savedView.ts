import type { Camera2D, Camera3D } from './camera'
import type { GridViewMode } from './renderer'
import type { Scene } from './scene'

/**
 * Where the grid view's cameras were left, kept in `sessionStorage` so that a
 * reload, or a focused route and back, opens the view where it was.
 *
 * Per tab, as `sessionStorage` is: two tabs on the monitor keep two views.
 * Only a camera the user has moved is kept; one still at its opening view is
 * left out, and is fitted to the canvas as usual. Moving between dashboards
 * needs none of this, since the shell keeps the map mounted.
 *
 * Storage can be unavailable (a private window, blocked site data) or hold
 * something else; then the view just opens as it always has.
 */
export type SavedView = {
  camera3D: Camera3D | null
  camera2D: Camera2D | null
}

const VIEW_KEY = 'pswamp.gridView.camera'
const MODE_KEY = 'pswamp.gridView.mode'

/** Which grid a camera was left on: a camera saved over another grid points
 *  at the wrong place, so it is not restored there. */
function gridKey(scene: Scene): string {
  const { minX, maxX, minY, maxY } = scene.bounds
  return [scene.buses.length, minX, maxX, minY, maxY].map(String).join(':')
}

export function loadView(scene: Scene): SavedView {
  try {
    const raw = sessionStorage.getItem(VIEW_KEY)
    if (raw) {
      const saved = JSON.parse(raw) as SavedView & { grid?: string }
      if (saved.grid === gridKey(scene)) {
        return { camera3D: saved.camera3D ?? null, camera2D: saved.camera2D ?? null }
      }
    }
  } catch {
    // Unavailable or unreadable: open at the fitted view.
  }
  return { camera3D: null, camera2D: null }
}

export function saveView(scene: Scene, view: SavedView): void {
  try {
    sessionStorage.setItem(VIEW_KEY, JSON.stringify({ grid: gridKey(scene), ...view }))
  } catch {
    // Not kept, then; the view still works.
  }
}

export function loadMode(): GridViewMode {
  try {
    return sessionStorage.getItem(MODE_KEY) === '2d' ? '2d' : '3d'
  } catch {
    return '3d'
  }
}

export function saveMode(mode: GridViewMode): void {
  try {
    sessionStorage.setItem(MODE_KEY, mode)
  } catch {
    // Not kept.
  }
}
