import { useCallback, useRef, useState } from 'react'

import { useServerSocket } from '@/hooks/useServerSocket'
import { fireCommand, postCommand } from '@/lib/commands'
import { TIME_WINDOW_API_PATH, TIME_WINDOW_WS_PATH } from '@/lib/servers'
import type { Wire } from '@/api/wire'

import { appendSamples, gapFor } from './appendSamples'

/** A column of the stream; `key` names it across layouts, which a past
 *  window is asked for by. */
export type ChannelInfo = Wire['Channel']

/**
 * The chart's data, held as plain arrays outside React entirely.
 *
 * At 10 Hz over a 1500-sample window this is the difference between a page that
 * idles and one that doesn't. Two costs are avoided, and they are worth
 * separating:
 *
 *  - Putting the samples in state would rebuild arrays of tens of thousands of
 *    numbers on every message, purely to hand them back to a canvas.
 *  - Even keeping the arrays in a ref, a `setState` to *signal* the update would
 *    still run a render pass ten times a second that produces no DOM change.
 *
 * So the socket writes here directly (see `onMessage` below) and the chart is
 * told to redraw through a subscription. React renders only when something it
 * actually owns changes: the channel list, or the connection status.
 */
export type WindowBuffer = {
  /** Time stamps, epoch seconds. */
  t: number[]
  /** One array per channel, parallel to `channels`. */
  series: (number | null)[][]
  channels: ChannelInfo[]
  /** Capacity, so appends know when to start discarding from the front. */
  capacity: number
  /** The window's length in seconds (`capacity` at the sampling rate), the
   *  chart's fixed x span; `null` when the rate is unknown. */
  span: number | null
  /** Samples further apart than this many seconds are not joined. */
  gap: number
}

type TimeWindowMessage = Wire['TimeWindowSlice']

export function emptyBuffer(): WindowBuffer {
  return { t: [], series: [], channels: [], capacity: 0, span: null, gap: gapFor(null) }
}

export function useTimeWindowSocket() {
  const buffer = useRef<WindowBuffer>(emptyBuffer())
  // Redraw subscribers, kept outside React so notifying them is not a render.
  const listeners = useRef(new Set<() => void>())

  // The chart's shape — not its data. Changing the selection genuinely does need
  // a render, because the series, legend and axes have to be rebuilt. The
  // catalogue (every channel there is to choose from) rides along: it changes
  // only with a full message too.
  const [shape, setShape] = useState<{
    channels: ChannelInfo[]
    samplingRate: number | null
    catalogue: ChannelInfo[]
  }>({ channels: [], samplingRate: null, catalogue: [] })

  const apply = useCallback((message: TimeWindowMessage) => {
    const buf = buffer.current

    if (message.mode === 'full') {
      buf.t = []
      buf.series = message.series.map(() => [])
      buf.gap = gapFor(message.sampling_rate)
      appendSamples(buf, message.t, message.series, buf.gap)
      buf.channels = message.channels ?? []
      buf.capacity = message.n_samples ?? message.t.length
      buf.span =
        message.n_samples && message.sampling_rate
          ? message.n_samples / message.sampling_rate
          : null
      // Only on a full message: on connect, on a selection change, and when
      // what this browser reads changes (a new layout, a replay and back).
      setShape({
        channels: buf.channels,
        samplingRate: message.sampling_rate,
        catalogue: message.catalogue ?? [],
      })
    } else {
      // An append with nothing to append to can only happen if a full message
      // and an append crossed on the wire; dropping it is harmless, since the
      // next full message re-establishes everything.
      if (buf.capacity === 0) return
      appendSamples(buf, message.t, message.series, buf.gap)
      // Trim from the front in one splice with the whole overflow, rather than
      // shifting per sample.
      const overflow = buf.t.length - buf.capacity
      if (overflow > 0) {
        buf.t.splice(0, overflow)
        buf.series.forEach((s) => s.splice(0, overflow))
      }
    }

    listeners.current.forEach((notify) => notify())
  }, [])

  const { status, connected } = useServerSocket<TimeWindowMessage>(TIME_WINDOW_WS_PATH, {
    onMessage: apply,
  })

  /** Subscribe to redraws. Returns an unsubscribe function. */
  const subscribe = useCallback((notify: () => void) => {
    listeners.current.add(notify)
    return () => {
      listeners.current.delete(notify)
    }
  }, [])

  /** Change what this view plots. The POST only records the choice server-side;
   *  the new traces arrive on the socket as the next `mode: 'full'` message, at
   *  the pusher's next tick — so nothing here waits on the response. Indices
   *  name columns of what is read now; on a new layout, or a switch to a
   *  replay, the server goes back to its default. */
  const selectChannels = useCallback((indices: number[]) => {
    fireCommand(
      'time-window',
      postCommand(`${TIME_WINDOW_API_PATH}/selection`, { body: { channels: indices } }),
    )
  }, [])

  /** Plot every channel of `measurement` (`f`), whatever this browser reads:
   *  the server keeps it across a new layout and a switch to a replay. */
  const selectMeasurement = useCallback((measurement: string) => {
    fireCommand(
      'time-window',
      postCommand(`${TIME_WINDOW_API_PATH}/selection`, { body: { measurement } }),
    )
  }, [])

  return {
    buffer,
    subscribe,
    channels: shape.channels,
    samplingRate: shape.samplingRate,
    catalogue: shape.catalogue,
    status,
    connected,
    selectChannels,
    selectMeasurement,
  }
}
