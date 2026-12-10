import {
  HistoryIcon,
  RadioIcon,
  SkipBackIcon,
  SkipForwardIcon,
  StepBackIcon,
  StepForwardIcon,
} from 'lucide-react'

import { Button } from '@/components/ui/button'

import { useMonitorTime, useSetMonitorTime } from './monitorTime'
import { eventsAt, stepToEvent } from './timeline'
import { TimeSlider } from './TimeSlider'
import { PAST_WINDOW_SECONDS } from './time-window/useTimeWindowHistory'
import { useTimeline } from './useTimeline'

/** How far a step moves the playhead: a third of the window, so each step keeps some of what was shown. */
const STEP_SECONDS = 10

/**
 * The shell's time, when it is not live: what instant the views show, a step
 * back or forward, and the way back to live. Nothing while live, so the map
 * keeps the room.
 *
 * Every provider reads the past, but the alarm list and the modules' statuses
 * stay live (an operator acts on them now).
 *
 * Under it, the slider over the open alarm's span (or the minutes around the
 * playhead), with every station's frequency drawn behind it (`TimeSlider`);
 * the steps are for moving by a few seconds, and the skips go to the previous
 * or next event on it (`useTimeline`: the alarm's start and end, its
 * operators' actions, the line outages). The event the playhead is at, after
 * a skip, is named beside them.
 */
export function MonitorTimeBar() {
  const time = useMonitorTime()
  if (time.mode !== 'past') return null
  return <PastTimeBar at={time.at} />
}

function PastTimeBar({ at }: { at: number }) {
  const setTime = useSetMonitorTime()
  const { span, events } = useTimeline(at)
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
        <span className="tabular-nums">
          {start.toLocaleDateString()} {start.toLocaleTimeString()} – {end.toLocaleTimeString()}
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
      <TimeSlider at={at} span={span} events={events} />
    </div>
  )
}
