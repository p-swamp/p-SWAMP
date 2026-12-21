import { type ReactNode, useEffect, useMemo } from 'react'

import { useMonitorTime } from '../monitorTime'
import { TimeWindowContext } from './timeWindowContext'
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
 */
export function TimeWindowData({
  measurement,
  children,
}: {
  measurement: string
  children: ReactNode
}) {
  const socket = useTimeWindowSocket()
  const { buffer, subscribe, channels, samplingRate, catalogue, status, connected } = socket
  const { selectChannels, selectMeasurement } = socket

  const wanted = useMemo(
    () => catalogue.filter((channel) => channel.measurement === measurement).map((channel) => channel.idx),
    [catalogue, measurement],
  )
  const ready =
    connected &&
    wanted.length > 0 &&
    channels.length === wanted.length &&
    channels.every((channel, i) => channel.idx === wanted[i])

  useEffect(() => {
    if (connected && channels.length > 0 && wanted.length > 0 && !ready) {
      selectMeasurement(measurement)
    }
  }, [connected, channels, wanted, ready, measurement, selectMeasurement])

  const time = useMonitorTime()
  const value = useMemo(
    () => ({
      buffer,
      subscribe,
      channels,
      samplingRate,
      catalogue,
      status,
      connected,
      selectChannels,
      selectMeasurement,
      ready,
      time,
    }),
    [buffer, subscribe, channels, samplingRate, catalogue, status, connected, selectChannels, selectMeasurement, ready, time],
  )
  return <TimeWindowContext value={value}>{children}</TimeWindowContext>
}
