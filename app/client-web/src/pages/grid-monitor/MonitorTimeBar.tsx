import {
  HistoryIcon,
  RadioIcon,
  SkipBackIcon,
  SkipForwardIcon,
  StepBackIcon,
  StepForwardIcon,
} from 'lucide-react'
import { useState } from 'react'

import { Button } from '@/components/ui/button'

import { fromLocalInput, toLocalInput, useMonitorTime, useSetMonitorTime } from './monitorTime'
import { eventsAt, stepToEvent } from './timeline'
import { TimeSlider } from './TimeSlider'
import { useRecorded } from './time-window/useRecorded'
import { PAST_WINDOW_SECONDS } from './time-window/useTimeWindowHistory'
import { useTimeline } from './useTimeline'

/**
 * How far behind now the history button puts the playhead: the recorders write every second
 * (`FLUSH_SECONDS`), so the last moments are not on disk yet.
 */
const RECORDING_LAG_SECONDS = 2

/** How far a step moves the playhead: a third of the window, so each step keeps some of what was shown. */
const STEP_SECONDS = 10

/**
 * The shell's time, when it is not live: what instant the views show, a step
 * back or forward, and the way back to live. Nothing while live, so the map
 * keeps the room.
 *
 * Every provider reads the past, but the alarm list and the modules' statuses
 * stay live (an operator acts on them now), and the bar says so rather than
 * letting them pass for the past.
 *
 * The playhead can be typed (`AtInput`, the viewer's local time), stepped a
 * few seconds, skipped to the previous or next event (`useTimeline`: the open
 * alarm's start and end, its operators' actions, the line outages), or dragged
 * on the slider under it (`TimeSlider`), over a span of five minutes to
 * everything recorded, with every station's frequency drawn behind it. The
 * event the playhead is at, after a skip, is named beside the buttons.
 */
export function MonitorTimeBar() {
  const time = useMonitorTime()
  if (time.mode !== 'past') return null
  return <PastTimeBar at={time.at} />
}

/**
 * The way into the past from live, for the map's title bar: the playhead just
 * behind now, where the time bar opens, to be dragged or typed further back.
 * Nothing while the monitor shows the past, where the bar has the way back.
 */
export function GoToPastButton() {
  const time = useMonitorTime()
  const setTime = useSetMonitorTime()
  if (time.mode !== 'live') return null
  return (
    <Button
      size="xs"
      variant="outline"
      title="Show the grid at an earlier time, from the recording"
      onClick={() => setTime({ mode: 'past', at: Math.floor(Date.now() / 1000) - RECORDING_LAG_SECONDS })}
    >
      <HistoryIcon className="size-3.5" />
      History
    </Button>
  )
}

/** The bar while the monitor shows the past; split off so that its hooks run only then. */
function PastTimeBar({ at }: { at: number }) {
  const setTime = useSetMonitorTime()
  const recorded = useRecorded()
  const timeline = useTimeline(at, recorded)
  const { events } = timeline
  const previous = stepToEvent(events, at, -1)
  const next = stepToEvent(events, at, 1)
  const here = eventsAt(events, at)
  const go = (place: number | null) => place !== null && setTime({ mode: 'past', at: place })

  const step = (seconds: number) => setTime({ mode: 'past', at: at + seconds })
  const start = new Date((at - PAST_WINDOW_SECONDS) * 1000)
  const end = new Date(at * 1000)

  return (
    <div className="flex shrink-0 flex-col gap-1 rounded-md border border-sky-300 bg-sky-50 px-2.5 py-1 text-xs text-sky-950 dark:border-sky-900/60 dark:bg-sky-950/40 dark:text-sky-100">
      <div className="flex flex-wrap items-center gap-2">
        <HistoryIcon className="size-3.5 shrink-0" />
        <span className="font-semibold">Recorded</span>
        <AtInput at={at} onChange={(next) => setTime({ mode: 'past', at: next })} />
        <span className="tabular-nums text-sky-900/80 dark:text-sky-100/70" title="The window the views show">
          {start.toLocaleTimeString()} – {end.toLocaleTimeString()}
        </span>
        <div className="flex items-center gap-1">
          <Button
            size="xs"
            variant="outline"
            aria-label="Previous event"
            title="Previous event"
            disabled={previous === null}
            onClick={() => go(previous)}
          >
            <SkipBackIcon className="size-3.5" />
          </Button>
          <Button
            size="xs"
            variant="outline"
            aria-label={`${STEP_SECONDS} s back`}
            title={`${STEP_SECONDS} s back`}
            onClick={() => step(-STEP_SECONDS)}
          >
            <StepBackIcon className="size-3.5" />
          </Button>
          <Button
            size="xs"
            variant="outline"
            aria-label={`${STEP_SECONDS} s forward`}
            title={`${STEP_SECONDS} s forward`}
            onClick={() => step(STEP_SECONDS)}
          >
            <StepForwardIcon className="size-3.5" />
          </Button>
          <Button
            size="xs"
            variant="outline"
            aria-label="Next event"
            title="Next event"
            disabled={next === null}
            onClick={() => go(next)}
          >
            <SkipForwardIcon className="size-3.5" />
          </Button>
        </div>
        {here.length > 0 && (
          <span
            className="min-w-0 truncate font-medium"
            role="status"
            title={here.map((event) => event.label).join('\n')}
          >
            {here.map((event) => event.label).join(' · ')}
          </span>
        )}
        <span className="min-w-0 truncate text-sky-900/80 dark:text-sky-100/70">
          From the recording; the alarm list and the module statuses stay live.
        </span>
        <Button
          size="xs"
          variant="outline"
          className="ml-auto"
          onClick={() => setTime({ mode: 'live' })}
        >
          <RadioIcon className="size-3.5" />
          Back to live
        </Button>
      </div>
      <TimeSlider at={at} recorded={recorded} timeline={timeline} />
    </div>
  )
}

/**
 * The playhead as a date and time to type, in the viewer's local time, to the
 * second. What is typed moves the playhead on Enter or when the field is left,
 * not on each keystroke (each move is a fetch per panel); a time in the future
 * is taken as now, where the recording ends.
 */
function AtInput({ at, onChange }: { at: number; onChange: (at: number) => void }) {
  const [draft, setDraft] = useState<string | null>(null)
  const commit = () => {
    const typed = draft === null ? null : fromLocalInput(draft)
    setDraft(null)
    if (typed !== null && typed !== at) onChange(Math.min(typed, Date.now() / 1000))
  }
  return (
    <input
      type="datetime-local"
      step={1}
      aria-label="Date and time shown"
      className="h-6 rounded-sm border border-sky-300 bg-background/60 px-1 tabular-nums dark:border-sky-900/60"
      value={draft ?? toLocalInput(at)}
      onChange={(event) => setDraft(event.target.value)}
      onBlur={commit}
      onKeyDown={(event) => {
        if (event.key === 'Enter') commit()
        if (event.key === 'Escape') setDraft(null)
      }}
    />
  )
}
