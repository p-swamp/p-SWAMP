import { BotIcon } from 'lucide-react'

import { cn } from '@/lib/utils'

import type { Alarm } from './useIslandingSocket'

type Note = NonNullable<Alarm['assistant']>

/**
 * What the alarm assistant (a local language model on the server) wrote about
 * the situation this alarm is part of, as it is written. Several alarms raised
 * together share one note. Nothing at all when the assistant is off.
 *
 * Always says that the text is generated, and offers what the model was given
 * ("What it saw"), so an operator can check it against the facts rather than
 * take it on trust.
 */
export function AssistantNote({
  note,
  compact = false,
  className,
}: {
  note: Alarm['assistant']
  compact?: boolean
  className?: string
}) {
  if (!note) return null
  return (
    <section
      aria-label="Assistant"
      aria-busy={note.state === 'waiting' || note.state === 'writing'}
      className={cn(
        'space-y-1.5 rounded-md border bg-muted/40 p-2',
        compact ? 'text-xs' : 'p-3 text-sm',
        className,
      )}
    >
      <h3 className="flex items-center gap-1.5 font-medium">
        <BotIcon className="size-3.5 text-muted-foreground" aria-hidden />
        Assistant
      </h3>
      {/* In the dock its column is 272 px high, shared with the events and
          the operator's buttons: a long text scrolls rather than push them
          out of sight. */}
      <div className={cn(compact && 'max-h-24 overflow-y-auto')}>
        <Body note={note} />
      </div>
      <p className="text-[11px] text-muted-foreground">
        {[note.model, note.elapsed_s !== null ? `${note.elapsed_s.toFixed(0)} s` : null, 'generated, may be wrong']
          .filter(Boolean)
          .join(' · ')}
      </p>
      {note.facts && (
        <details className="text-[11px]">
          <summary className="cursor-pointer text-muted-foreground select-none">What it saw</summary>
          <pre className="mt-1 max-h-48 overflow-auto rounded border bg-background p-2 whitespace-pre-wrap">
            {note.facts}
          </pre>
        </details>
      )}
    </section>
  )
}

function Body({ note }: { note: Note }) {
  switch (note.state) {
    case 'waiting':
      return <p className="text-muted-foreground italic">Waiting for related alarms…</p>
    case 'failed':
      return (
        <p className="text-muted-foreground">
          Assistant unavailable{note.error ? `: ${note.error}` : '.'}
        </p>
      )
    default:
      return (
        <p className="leading-relaxed whitespace-pre-wrap">
          {note.text || <span className="text-muted-foreground italic">Thinking…</span>}
          {note.state === 'writing' && (
            <span
              aria-hidden
              className="ml-0.5 inline-block h-[1em] w-1.5 animate-pulse bg-foreground/60 align-text-bottom"
            />
          )}
        </p>
      )
  }
}
