import { useState } from 'react'
import {
  HistoryIcon,
  RadioIcon,
  SkipBackIcon,
  SkipForwardIcon,
  StepBackIcon,
  StepForwardIcon,
} from 'lucide-react'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'

import { fromLocalInput, toLocalInput, useSetMonitorTime } from '../monitorTime'
import { eventsAt, stepToEvent, type TimelineEvent } from '../timeline'
import { PAST_WINDOW_SECONDS } from '../time-window/useTimeWindowHistory'

/** How far a step moves the playhead: a third of the window, so each step keeps some of what was shown. */
const STEP_SECONDS = 10

/**
 * How far behind now the History button puts the playhead: the recorders write every second
 * (`FLUSH_SECONDS`), so the last moments are not on disk yet.
 */
const RECORDING_LAG_SECONDS = 2

/** The bar's colours at a past time: a recording, not the live grid. */
export const RECORDED_COLOURS =
  'border-sky-300 bg-sky-50 text-sky-950 dark:border-sky-900/60 dark:bg-sky-950/40 dark:text-sky-100'

/** In place of the player's badge at a past time: what is shown is recorded. */
export function RecordedBadge() {
  return (
    <Badge className="bg-sky-700 text-white">
      <HistoryIcon className="size-3" />
      Recorded
    </Badge>
  )
}

/**
 * The way into the live grid's past from live: the playhead just behind now, to be dragged or
 * typed further back.
 */
export function GoToPastButton() {
  const setTime = useSetMonitorTime()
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

/**
 * The player's bar at a past time (`?time=past&at=`): what instant the views
 * show, typed or stepped, and the way back to live.
 *
 * Every provider reads the past, but the alarm list and the modules' statuses
 * stay live (an operator acts on them now), and the bar says so rather than
 * letting them pass for the past.
 *
 * The playhead can be typed (`AtInput`, the viewer's local time), stepped a
 * few seconds, or, given the span's `events` (`useTimeline`: the open alarm's
 * start and end, its operators' actions, the line outages), skipped to the
 * previous or next of them, and the event it is at is then named. The slider
 * under the bar (`TimeSlider`) takes it further.
 */
export function RecordedTime({ at, events }: { at: number; events?: TimelineEvent[] }) {
  const setTime = useSetMonitorTime()
  const go = (place: number | null) => place !== null && setTime({ mode: 'past', at: place })
  const step = (seconds: number) => go(at + seconds)
  const previous = events ? stepToEvent(events, at, -1) : null
  const next = events ? stepToEvent(events, at, 1) : null
  const here = events ? eventsAt(events, at) : []
  const start = new Date((at - PAST_WINDOW_SECONDS) * 1000)
  const end = new Date(at * 1000)

  return (
    <>
      <AtInput at={at} onChange={go} />
      <span className="tabular-nums text-sky-900/80 dark:text-sky-100/70" title="The window the views show">
        {start.toLocaleTimeString()} – {end.toLocaleTimeString()}
      </span>
      <div className="flex items-center gap-1">
        {events && (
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
        )}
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
        {events && (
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
        )}
      </div>
      {here.length > 0 && (
        <span className="min-w-0 truncate font-medium" role="status" title={here.map((event) => event.label).join('\n')}>
          {here.map((event) => event.label).join(' · ')}
        </span>
      )}
      <span className="min-w-0 truncate text-sky-900/80 dark:text-sky-100/70">
        From the recording; the alarm list and the module statuses stay live.
      </span>
      <Button size="xs" variant="outline" className="ml-auto" onClick={() => setTime({ mode: 'live' })}>
        <RadioIcon className="size-3.5" />
        Back to live
      </Button>
    </>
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
