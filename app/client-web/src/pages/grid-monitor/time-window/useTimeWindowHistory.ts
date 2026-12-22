import { useCallback, useEffect, useRef, useState } from 'react'

import type { Wire } from '@/api/wire'
import type { ConnStatus } from '@/hooks/useServerSocket'
import { resolveApiUrl, TIME_WINDOW_API_PATH } from '@/lib/servers'

import type { MonitorTime } from '../monitorTime'
import { gapFor } from './appendSamples'
import { type ChannelInfo, emptyBuffer, type WindowBuffer } from './useTimeWindowSocket'

/** The seconds a past window spans, ending at the playhead: what live shows. */
export const PAST_WINDOW_SECONDS = 30
/** Points asked for: more than a 30 s window holds at 50 Hz, so it comes back
 *  whole; a longer window would come back thinned. */
const POINTS = 2000

const IDLE: ConnStatus = { kind: 'connecting', label: 'Not showing a past time' }
const LOADING: ConnStatus = { kind: 'connecting', label: 'Reading the recording…' }

type History = Wire['TimeWindowHistory']

/**
 * The measurement window at a past time, fetched from the server's recording
 * of the frames (`GET /api/time-window/history`), into a buffer of the same
 * shape the socket fills, so a view cannot tell the two apart.
 *
 * A fetch, not a socket that plays: one window per playhead, fetched again
 * when the playhead moves. This is the trial step 5 of
 * `doc/WIP-adr-019-plan.md` describes.
 *
 * Asks for `channels` by their `key`, which holds across layouts; their `idx`
 * is the live layout's and means nothing in a recording.
 */
export function useTimeWindowHistory(time: MonitorTime, channels: ChannelInfo[]) {
  const buffer = useRef<WindowBuffer>(emptyBuffer())
  const listeners = useRef(new Set<() => void>())

  const at = time.mode === 'past' ? time.at : null
  // A string, so the effect runs again when the channels do, not when the array is new.
  const keys = channels.map((channel) => channel.key).join('\n')
  const request = at === null || keys === '' ? null : `${at}\n${keys}`

  // What the last answered request gave; set only when a fetch answers, so the
  // status of the request in flight is derived below rather than set.
  const [result, setResult] = useState<{
    request: string
    status: ConnStatus
    channels: ChannelInfo[]
    samplingRate: number | null
  } | null>(null)

  useEffect(() => {
    if (request === null || at === null) return
    const wanted = channels
    const abort = new AbortController()
    const answer = (status: ConnStatus, samplingRate: number | null = null) =>
      setResult({ request, status, channels: wanted, samplingRate })
    const query = new URLSearchParams({
      start: new Date((at - PAST_WINDOW_SECONDS) * 1000).toISOString(),
      end: new Date(at * 1000).toISOString(),
      points: String(POINTS),
    })
    for (const key of keys.split('\n')) query.append('channels', key)
    fetch(resolveApiUrl(`${TIME_WINDOW_API_PATH}/history?${query}`), { signal: abort.signal })
      .then(async (response) => {
        if (response.status === 404) {
          answer({
            kind: 'offline',
            label: 'The server records no measurements, so there is no past to show.',
            isError: false,
          })
          return
        }
        if (!response.ok) throw new Error(`${response.status} ${await response.text()}`)
        const body: History = await response.json()
        fill(buffer.current, body, wanted)
        answer(
          body.t.length > 0
            ? { kind: 'online' }
            : { kind: 'offline', label: 'Nothing was recorded in this window.', isError: false },
          rateOf(body),
        )
        listeners.current.forEach((notify) => notify())
      })
      .catch((error: unknown) => {
        if (abort.signal.aborted) return
        console.warn('time-window history:', error)
        answer({ kind: 'offline', label: 'The recording could not be read.', isError: true })
      })
    return () => abort.abort()
    // `channels` is read through `keys` (in `request`): a new array of the same channels is no change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [request])

  // While the next window loads, the last one stays up: a step of the playhead
  // swaps the traces when they arrive rather than blanking the chart meanwhile.
  const shown = request === null ? null : result
  const status: ConnStatus = request === null ? IDLE : (shown?.status ?? LOADING)

  const subscribe = useCallback((notify: () => void) => {
    listeners.current.add(notify)
    return () => {
      listeners.current.delete(notify)
    }
  }, [])

  return {
    buffer,
    subscribe,
    channels: shown?.channels ?? [],
    samplingRate: shown?.samplingRate ?? null,
    status,
    connected: status.kind === 'online',
  }
}

/**
 * The reply into the buffer. A thinned reply (a window longer than `POINTS`
 * frames) is drawn as its envelope: each bucket's least value at its start and
 * its greatest half a bucket on, so the trace sweeps the band between them.
 */
function fill(buf: WindowBuffer, body: History, channels: ChannelInfo[]) {
  const t = body.t.map((v) => v ?? NaN)
  if (body.series) {
    buf.t = t
    buf.series = body.series.map((values) => [...values])
  } else {
    const half = (body.bucket_s ?? 0) / 2
    buf.t = t.flatMap((start) => [start, start + half])
    buf.series = (body.low ?? []).map((low, i) =>
      low.flatMap((least, k) => [least, body.high?.[i]?.[k] ?? null]),
    )
  }
  buf.channels = channels
  buf.capacity = buf.t.length
  buf.span = PAST_WINDOW_SECONDS
  // A thinned reply's points are half a bucket apart: joined as long as no bucket is missing.
  buf.gap = body.series ? gapFor(rateOf(body)) : Math.max(gapFor(null), 1.5 * (body.bucket_s ?? 0))
}

/** Frames per second in a full-rate reply; `null` when thinned or too short to tell. */
function rateOf(body: History): number | null {
  const t = body.t
  if (!body.series || t.length < 2) return null
  const first = t[0]
  const last = t[t.length - 1]
  if (first == null || last == null || last <= first) return null
  return Math.round((t.length - 1) / (last - first))
}
