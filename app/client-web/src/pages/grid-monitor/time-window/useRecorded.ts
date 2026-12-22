import { useEffect, useState } from 'react'

import { resolveApiUrl, TIME_WINDOW_API_PATH } from '@/lib/servers'

import type { Recorded } from '../overview'

/**
 * What the recorder of frames holds (`GET /api/time-window/coverage`), read
 * once when the time bar opens: its start is how far back there is anything
 * to show. `null` until it answers, and when the pipeline records no frames
 * (a 404): the slider then offers no "everything recorded" and shades nothing.
 */
export function useRecorded(): Recorded | null {
  const [recorded, setRecorded] = useState<Recorded | null>(null)
  useEffect(() => {
    const abort = new AbortController()
    fetch(resolveApiUrl(`${TIME_WINDOW_API_PATH}/coverage`), { signal: abort.signal })
      .then((response) => (response.ok ? (response.json() as Promise<Recorded>) : null))
      .then(setRecorded)
      .catch(() => {})
    return () => abort.abort()
  }, [])
  return recorded
}
