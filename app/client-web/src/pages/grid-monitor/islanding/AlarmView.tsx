import { useCallback, useMemo, useState } from 'react'

import { Button } from '@/components/ui/button'

import { islandColor, islandName, TRACE_COLOR } from '../palette'
import { PhasorDial } from '../phasors/PhasorDial'
import { usePhasorsData } from '../phasors/phasorsContext'
import { TimeWindowChart } from '../time-window/TimeWindowChart'
import { useTimeWindowData } from '../time-window/timeWindowContext'
import type { ChannelInfo } from '../time-window/useTimeWindowSocket'
import { useIslandingData } from './islandingContext'
import { useAlarmCapture } from './useAlarmCapture'
import type { Alarm, Island } from './useIslandingSocket'

// Constants: the height is a dependency of the effect that builds the plot. The
// captured view gives some of the dock's height to its slider.
const CHART_HEIGHT = 208
const CAPTURED_CHART_HEIGHT = 176

/** The module whose alarms get the islanding view: the islands' colours and the phasors. */
const ISLANDING_MODULE = 'islanding-detection'

function clock(t: number): string {
  const date = new Date(t * 1000)
  const ms = String(date.getMilliseconds()).padStart(3, '0')
  return `${date.toLocaleTimeString(undefined, { hour12: false })}.${ms}`
}

/**
 * The view that goes with an alarm — the right-hand side of the Qt
 * `AlarmHandlingDialogue`, chosen there by which application raised it.
 *
 * For an islanding alarm that is `IslandingAlarmView`: every station's
 * frequency, coloured by the island it is in, beside the voltage phasors
 * coloured the same way — so the split is visible both as a band of traces
 * parting and as a group of phasors swinging away. Any other alarm gets what
 * Qt's default view gives it, the frequencies alone.
 *
 * Like Qt's, it shows the alarm's own span: the server keeps every sample from
 * before the alarm was raised (back over the detector's window) until after it
 * cleared, and the slider goes back through it — the phasors and the islands'
 * colours are those of the instant under it. At its right end it follows the
 * newest sample, as the alarm goes on: the chart is then extended from the main
 * window's live frequency stream, ten times a second, and the phasors and the
 * islands are the live ones. An alarm the server keeps no capture of (one of
 * the oldest, or raised before it started) falls back to the live window.
 */
export function AlarmView({ alarm }: { alarm: Alarm }) {
  // The instant the slider is on; null follows the newest sample.
  const [pinned, setPinned] = useState<number | null>(null)
  const { buffer, subscribe } = useTimeWindowData()
  const live = useMemo(() => ({ buffer, subscribe }), [buffer, subscribe])
  const captured = useAlarmCapture(alarm.uuid, pinned, live, alarm.t_end)
  if (captured.missing) return <LiveAlarmView alarm={alarm} />
  return <CapturedAlarmView alarm={alarm} captured={captured} pinned={pinned} setPinned={setPinned} />
}

function useIslandColours(alarm: Alarm, islands: Island[] | undefined) {
  const byIsland = alarm.app_name === ISLANDING_MODULE
  const islandOf = useMemo(() => {
    const map = new Map<string, number>()
    for (const island of islands ?? []) {
      island.stations.forEach((station) => map.set(station.trim(), island.index))
    }
    return map
  }, [islands])
  const strokeOf = useCallback(
    (channel: ChannelInfo) =>
      byIsland ? islandColor(islandOf.get(channel.station.trim())) : TRACE_COLOR,
    [byIsland, islandOf],
  )
  return { byIsland, strokeOf }
}

function IslandLegend({ islands }: { islands: Island[] | undefined }) {
  return (
    <ul className="w-24 shrink-0 space-y-1 text-xs">
      {(islands ?? []).map((island) => (
        <li key={island.index} className="flex items-center gap-1.5">
          <span
            className="size-2.5 shrink-0 rounded-full ring-1 ring-foreground/20"
            style={{ background: islandColor(island.index) }}
          />
          {islandName(island.index)}
        </li>
      ))}
    </ul>
  )
}

function CapturedAlarmView({
  alarm,
  captured,
  pinned,
  setPinned,
}: {
  alarm: Alarm
  captured: ReturnType<typeof useAlarmCapture>
  pinned: number | null
  setPinned: (t: number | null) => void
}) {
  const { capture, instant, following, buffer, subscribe, channels, newest } = captured
  // Following a capture that grows: the live phasors and islands, as the rest of the window shows.
  const { state: liveIslanding } = useIslandingData()
  const livePhasors = usePhasorsData().state
  const islands = following ? liveIslanding?.islanding?.islands : instant?.islanding?.islands
  const dial = following
    ? { phasors: livePhasors?.phasors, magRef: livePhasors?.mag_ref, angRef: livePhasors?.ang_ref, t: newest }
    : { phasors: instant?.phasors, magRef: instant?.mag_ref, angRef: instant?.ang_ref, t: instant?.t }
  const { byIsland, strokeOf } = useIslandColours(alarm, islands)

  const first = capture?.t.find((t) => t !== null) ?? null
  const last = newest ?? capture?.t.findLast((t) => t !== null) ?? null
  const step = capture?.sampling_rate ? 1 / capture.sampling_rate : 0.02

  const markers = useMemo(
    () => [
      { t: alarm.t_start, label: 'Alarm start' },
      ...(alarm.t_end !== null ? [{ t: alarm.t_end, label: 'Alarm end' }] : []),
      ...(pinned !== null && instant ? [{ t: instant.t, label: '' }] : []),
    ],
    [alarm.t_start, alarm.t_end, pinned, instant],
  )

  if (!capture || first === null || last === null) {
    return (
      <div className="flex min-w-0 flex-1 items-center justify-center text-xs text-muted-foreground">
        Loading the alarm's measurements…
      </div>
    )
  }

  return (
    <div className="flex min-w-0 flex-1 items-start gap-2">
      <div className="min-w-0 flex-1 space-y-1">
        <TimeWindowChart
          buffer={buffer}
          subscribe={subscribe}
          channels={channels}
          height={CAPTURED_CHART_HEIGHT}
          legend={false}
          strokeOf={strokeOf}
          markers={markers}
          yLabel="f [Hz]"
        />
        <div className="flex items-center gap-2 text-xs">
          <input
            type="range"
            aria-label="Time in the alarm"
            className="h-1 min-w-24 flex-1"
            min={first}
            max={last}
            step={step}
            value={pinned ?? last}
            onChange={(event) => {
              const t = Number(event.target.value)
              setPinned(t >= last - step ? null : t)
            }}
          />
          <span className="tabular-nums" data-testid="alarm-cursor">
            {dial.t != null ? clock(dial.t) : '—'}
          </span>
          {pinned === null ? (
            <span className="text-muted-foreground">
              {capture.capturing ? 'newest' : 'end'}
            </span>
          ) : (
            <Button size="xs" variant="outline" onClick={() => setPinned(null)}>
              {capture.capturing ? 'Newest' : 'End'}
            </Button>
          )}
          {capture.truncated && <span className="text-muted-foreground">cut short</span>}
        </div>
      </div>
      {byIsland && (
        <>
          <div className="shrink-0">
            <PhasorDial
              phasors={dial.phasors ?? []}
              magRef={dial.magRef ?? null}
              angRef={dial.angRef ?? null}
              equalLengths
              rotateToMean
              size={CHART_HEIGHT + 8}
            />
          </div>
          <IslandLegend islands={islands} />
        </>
      )}
    </div>
  )
}

/** The view without a capture: the live window and the live phasors, as before captures. */
function LiveAlarmView({ alarm }: { alarm: Alarm }) {
  const { state } = useIslandingData()
  const { buffer, subscribe, channels } = useTimeWindowData()
  const phasors = usePhasorsData()
  const islands = state?.islanding?.islands
  const { byIsland, strokeOf } = useIslandColours(alarm, islands)
  const markers = useMemo(
    () => [
      { t: alarm.t_start, label: 'Alarm start' },
      ...(alarm.t_end !== null ? [{ t: alarm.t_end, label: 'Alarm end' }] : []),
    ],
    [alarm.t_start, alarm.t_end],
  )

  return (
    <div className="flex min-w-0 flex-1 items-start gap-2">
      <div className="min-w-0 flex-1 space-y-1">
        <TimeWindowChart
          buffer={buffer}
          subscribe={subscribe}
          channels={channels}
          height={CAPTURED_CHART_HEIGHT}
          legend={false}
          strokeOf={strokeOf}
          markers={markers}
          yLabel="f [Hz]"
        />
        <p className="text-xs text-muted-foreground">
          No measurements kept for this alarm (one of the oldest, or raised before the server
          started): the last 30 s, live.
        </p>
      </div>
      {byIsland && (
        <>
          <div className="shrink-0">
            <PhasorDial
              phasors={phasors.state?.phasors ?? []}
              magRef={phasors.state?.mag_ref ?? null}
              angRef={phasors.state?.ang_ref ?? null}
              equalLengths
              rotateToMean
              size={CHART_HEIGHT + 8}
            />
          </div>
          <IslandLegend islands={islands} />
        </>
      )}
    </div>
  )
}
