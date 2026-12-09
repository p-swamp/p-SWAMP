import { type ReactNode, useEffect, useMemo } from 'react'

import { useMonitorTime } from '../monitorTime'
import { TimeWindowContext } from './timeWindowContext'
import { useTimeWindowHistory } from './useTimeWindowHistory'
import { useTimeWindowSocket } from './useTimeWindowSocket'

/**
 * Opens the time-window socket once and asks it for one whole measurement.
 *
 * The server's opening selection is the first eight stations' frequencies,
 * which suits a chart with a legend. The main window wants what the
 * Qt frequency dock plots — **every** station's frequency — so this selects
 * `measurement` once the socket is up, and the server keeps it: across a new
 * layout, and across a switch to a replay and back, whose channels are others.
 *
 * It waits for the first message rather than for the socket to open: a command
 * is a POST, which needs the server to have registered this view, and the
 * message is what proves it has. A reconnect starts over with the server's
 * default, so the selection is asked for whenever what is shown is not every
 * channel of `measurement` in the catalogue — which also makes it
 * self-correcting, with nothing to remember.
 *
 * At a past time (`useMonitorTime`) it provides the window ending at the
 * playhead instead, fetched from the recording (`useTimeWindowHistory`), in
 * the same shape: the views read the one or the other without knowing. The
 * socket stays open meanwhile, so going back to live is immediate.
 */
export function TimeWindowData({
  measurement,
  children,
}: {
  measurement: string
  children: ReactNode
}) {
  const live = useTimeWindowSocket()
  const { channels, catalogue, connected, selectChannels, selectMeasurement } = live

  const wantedChannels = useMemo(
    () => catalogue.filter((channel) => channel.measurement === measurement),
    [catalogue, measurement],
  )
  const wanted = useMemo(() => wantedChannels.map((channel) => channel.idx), [wantedChannels])
  const liveReady =
    connected &&
    wanted.length > 0 &&
    channels.length === wanted.length &&
    channels.every((channel, i) => channel.idx === wanted[i])

  useEffect(() => {
    if (connected && channels.length > 0 && wanted.length > 0 && !liveReady) {
      selectMeasurement(measurement)
    }
  }, [connected, channels, wanted, liveReady, measurement, selectMeasurement])

  const time = useMonitorTime()
  const past = useTimeWindowHistory(time, wantedChannels)
  const source = time.mode === 'past' ? past : live
  const ready = time.mode === 'past' ? past.connected : liveReady
  const value = useMemo(
    () => ({
      buffer: source.buffer,
      subscribe: source.subscribe,
      channels: source.channels,
      samplingRate: source.samplingRate,
      catalogue,
      status: source.status,
      connected: source.connected,
      selectChannels,
      selectMeasurement,
      ready,
      time,
    }),
    [source.buffer, source.subscribe, source.channels, source.samplingRate, catalogue, source.status, source.connected, selectChannels, selectMeasurement, ready, time],
  )
  return <TimeWindowContext value={value}>{children}</TimeWindowContext>
}
