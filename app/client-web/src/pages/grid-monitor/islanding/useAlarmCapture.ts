import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import type { Wire } from '@/api/wire'
import { ISLANDING_API_PATH, resolveApiUrl } from '@/lib/servers'

import type { TimeWindowValue } from '../time-window/timeWindowContext'
import type { ChannelInfo, WindowBuffer } from '../time-window/useTimeWindowSocket'

export type AlarmCapture = Wire['AlarmCapture']
export type AlarmCaptureInstant = Wire['AlarmCaptureInstant']

/** The live stream the chart is extended with: the main window's frequencies. */
export type LiveFrequencies = Pick<TimeWindowValue, 'buffer' | 'subscribe'>

/** How often a capture that is still growing is fetched again: it is thinned there, so the
 *  buffer the live samples are appended to stays bounded however long the alarm lasts. */
const REFRESH_MS = 30_000
/** How long the slider must rest before its instant is fetched. */
const SETTLE_MS = 40
/** Seconds the server goes on capturing after an alarm cleared (`POST_ROLL_S` in capture.py). */
const POST_ROLL_S = 10

const lastOf = (buffer: WindowBuffer): number | null =>
  buffer.t.length ? buffer.t[buffer.t.length - 1] : null

const captureUrl = (uuid: string) =>
  resolveApiUrl(`${ISLANDING_API_PATH}/alarms/${encodeURIComponent(uuid)}/capture`)

/**
 * An alarm's capture (`GET /api/islanding/alarms/{uuid}/capture`): every
 * station's frequency from before the alarm was raised until after it cleared,
 * which the server keeps for every alarm, whether anyone was watching or not.
 *
 * **While it grows, the chart is extended from the live stream.** The capture
 * gives what is missing, from before the alarm up to the moment it was fetched;
 * every sample of the main window's frequency stream newer than that is
 * appended as it arrives (ten times a second), matched by station, up to
 * `POST_ROLL_S` past the alarm's end. The capture is fetched again every
 * `REFRESH_MS`, which re-thins the whole of it, and the live samples newer than
 * that are appended again: the live window holds 30 s, so there is no gap.
 *
 * The instant at `at` (full resolution: phasors and the islanding assessment in
 * force) is fetched when the slider settles. While the view follows the newest
 * sample of a capture still growing (`following`) it is not fetched: the view
 * shows the live phasors and islands then, as the rest of the window does.
 *
 * `missing` is true when the server keeps no capture of the alarm (one of the
 * oldest, or raised before the server started).
 *
 * One alarm per mount: the view is keyed by the alarm's uuid, so another alarm
 * starts from nothing rather than from this one's state.
 */
export function useAlarmCapture(
  uuid: string,
  at: number | null,
  live: LiveFrequencies,
  alarmEnd: number | null,
) {
  const [capture, setCapture] = useState<AlarmCapture | null>(null)
  const [missing, setMissing] = useState(false)
  const [instant, setInstant] = useState<AlarmCaptureInstant | null>(null)
  /** The newest time the chart holds: the slider's right end, which moves with the live samples. */
  const [newest, setNewest] = useState<number | null>(null)

  const buffer = useRef<WindowBuffer>({ t: [], series: [], channels: [], capacity: 0 })
  const listeners = useRef(new Set<() => void>())
  const subscribe = useCallback((notify: () => void) => {
    listeners.current.add(notify)
    return () => {
      listeners.current.delete(notify)
    }
  }, [])

  // Read by the live appender, which runs outside React.
  const captureRef = useRef<AlarmCapture | null>(null)
  const endRef = useRef(alarmEnd)
  const liveRef = useRef(live)
  useEffect(() => {
    endRef.current = alarmEnd
    liveRef.current = live
  }, [alarmEnd, live])

  /** Append the live samples newer than the buffer's last; whether any were. */
  const appendLive = useCallback((): boolean => {
    const held = captureRef.current
    const source = liveRef.current.buffer.current
    if (!held?.capturing || !source || source.t.length === 0) return false
    const target = buffer.current
    const last = target.t.length ? target.t[target.t.length - 1] : -Infinity
    const until = endRef.current === null ? Infinity : endRef.current + POST_ROLL_S
    const column = new Map(source.channels.map((channel, i) => [channel.station.trim(), i]))
    const from = held.stations.map((station) => column.get(station.trim()) ?? -1)
    let added = false
    for (let i = 0; i < source.t.length; i++) {
      const t = source.t[i]
      if (!(t > last) || t > until) continue
      target.t.push(t)
      from.forEach((j, k) => target.series[k]?.push(j >= 0 ? (source.series[j]?.[i] ?? null) : null))
      added = true
    }
    return added
  }, [])

  // The capture: once, then again while it grows, and once more when the alarm clears.
  useEffect(() => {
    let live = true
    let timer: ReturnType<typeof setTimeout> | undefined
    const load = async () => {
      try {
        const response = await fetch(captureUrl(uuid))
        if (!live) return
        if (response.status === 404) {
          setMissing(true)
          return
        }
        if (!response.ok) throw new Error(String(response.status))
        const body = (await response.json()) as AlarmCapture
        if (!live) return
        // The buffer before the state: the chart reads it when it builds, which is before this
        // component's own effects run.
        captureRef.current = body
        buffer.current = {
          t: body.t.map((v) => v ?? NaN),
          series: body.f,
          channels: [],
          capacity: body.t.length,
        }
        appendLive()
        setCapture(body)
        setNewest(lastOf(buffer.current))
        listeners.current.forEach((notify) => notify())
        if (body.capturing) timer = setTimeout(load, REFRESH_MS)
      } catch (error) {
        console.error('alarm capture fetch failed', error)
        if (live) timer = setTimeout(load, REFRESH_MS)
      }
    }
    load()
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [uuid, alarmEnd, appendLive])

  // Each batch of the live stream, while the capture grows.
  const liveSubscribe = live.subscribe
  useEffect(
    () =>
      liveSubscribe(() => {
        if (!appendLive()) return
        setNewest(lastOf(buffer.current))
        listeners.current.forEach((notify) => notify())
      }),
    [liveSubscribe, appendLive],
  )

  // One channel per station: the chart rebuilds when this changes, so it changes only with the stations.
  const stationKey = capture?.stations.join('\n') ?? ''
  const channels = useMemo<ChannelInfo[]>(
    () =>
      stationKey
        ? stationKey.split('\n').map((station, idx) => ({
            idx,
            station,
            channel: 'f',
            measurement: 'f',
            label: `${station} Frequency`,
          }))
        : [],
    [stationKey],
  )

  // The instant under the slider; at the newest end of a capture that has stopped, its last sample.
  const following = at === null && capture?.capturing === true
  useEffect(() => {
    if (missing || following || !capture) return
    const controller = new AbortController()
    const timer = setTimeout(async () => {
      const query = at === null ? '' : `?t=${at}`
      try {
        const response = await fetch(`${captureUrl(uuid)}/at${query}`, { signal: controller.signal })
        if (response.ok) setInstant((await response.json()) as AlarmCaptureInstant)
      } catch (error) {
        if (!controller.signal.aborted) console.error('alarm capture instant fetch failed', error)
      }
    }, SETTLE_MS)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [uuid, at, missing, following, capture])

  return { capture, missing, instant, following, buffer, subscribe, channels, newest }
}
