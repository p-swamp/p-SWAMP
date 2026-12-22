import { useEffect, useState } from 'react'

import type { ConnStatus } from '@/hooks/useServerSocket'
import { resolveApiUrl } from '@/lib/servers'

import type { MonitorTime } from './monitorTime'

const IDLE: ConnStatus = { kind: 'connecting', label: 'Not showing a past time' }
const LOADING: ConnStatus = { kind: 'connecting', label: 'Reading the recording…' }

/**
 * A panel's state at a past time: `GET <apiPath>/past?at=`, fetched again
 * each time the playhead moves, in the shape its socket sends. What a provider
 * provides instead of its socket's message when the shell's time is past, so
 * the views beneath cannot tell the two apart.
 *
 * A fetch per playhead, not a socket that plays: the trial of
 * `doc/WIP-adr-019-plan.md`, step 5. While the next state loads, the last one
 * stays up, so a step of the playhead swaps what is shown rather than
 * blanking it. A 404 (nothing recorded) shows the server's reason.
 *
 * `null` state and an idle status while live: the provider reads its socket.
 */
export function usePastState<T>(apiPath: string, time: MonitorTime) {
  const at = time.mode === 'past' ? time.at : null
  const [result, setResult] = useState<{ at: number; state: T | null; status: ConnStatus } | null>(
    null,
  )

  useEffect(() => {
    if (at === null) return
    const abort = new AbortController()
    const answer = (state: T | null, status: ConnStatus) => setResult({ at, state, status })
    const query = new URLSearchParams({ at: new Date(at * 1000).toISOString() })
    fetch(resolveApiUrl(`${apiPath}/past?${query}`), { signal: abort.signal })
      .then(async (response) => {
        if (response.status === 404) {
          const detail = await response.json().then(
            (body: { detail?: string }) => body.detail,
            () => undefined,
          )
          answer(null, {
            kind: 'offline',
            label: `Nothing recorded to show: ${detail ?? 'not found'}.`,
            isError: false,
          })
          return
        }
        if (!response.ok) throw new Error(`${response.status} ${await response.text()}`)
        answer((await response.json()) as T, { kind: 'online' })
      })
      .catch((error: unknown) => {
        if (abort.signal.aborted) return
        console.warn(`${apiPath}/past:`, error)
        answer(null, { kind: 'offline', label: 'The recording could not be read.', isError: true })
      })
    return () => abort.abort()
  }, [apiPath, at])

  const shown = at === null ? null : result
  const status: ConnStatus = at === null ? IDLE : (shown?.status ?? LOADING)
  return { state: shown?.state ?? null, status, connected: status.kind === 'online' }
}
