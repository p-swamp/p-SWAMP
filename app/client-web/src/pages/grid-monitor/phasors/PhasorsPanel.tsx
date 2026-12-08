import { useState } from 'react'
import { CompassIcon, WifiOffIcon } from 'lucide-react'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'

import { Panel } from '../Panel'
import type { PanelVariant } from '../variant'
import { PhasorDial } from './PhasorDial'
import { usePhasorsData } from './phasorsContext'

/** One entry of the colour key beside the dial. */
export type PhasorKeyItem = { color: string; label: string }

/**
 * Voltage phasors — the web counterpart of p-SWAMP's Qt voltage phasor plot.
 *
 * Reads the same measurement window the frequency dock does: the live grid's,
 * one for every viewer. When a part of the grid separates, its stations' phasors
 * drift away from the rest of the dial.
 *
 * In one colour unless the view it is on colours them: the islanding dashboard
 * passes `colorOf` (each station's island) and the `colorKey` that explains it.
 */
export function PhasorsPanel({
  variant = 'dashboard',
  colorOf,
  colorKey = [],
  subtitle = 'Bus voltage phasors across the grid',
}: {
  variant?: PanelVariant
  colorOf?: (station: string) => string
  /** Listed beside the dial when more than one colour is in it. */
  colorKey?: PhasorKeyItem[]
  subtitle?: string
}) {
  const [equalLengths, setEqualLengths] = useState(true)
  const [rotateToMean, setRotateToMean] = useState(true)
  const [showLabels, setShowLabels] = useState(true)
  const { state, status, connected } = usePhasorsData()
  const compact = variant === 'dashboard'

  const ready = connected && state !== null

  return (
    <Panel
      title="Voltage phasors"
      subtitle={subtitle}
      status={status}
      ready={ready}
      focusedClassName="w-full max-w-2xl"
      focusHref="/phasors"
      variant={variant}
      minBodyClass="min-h-[320px]"
      badge={
        connected ? (
          <Badge>
            <CompassIcon className="size-3" />
            {state?.phasors.length ?? 0}
          </Badge>
        ) : (
          <Badge variant="outline" className="text-muted-foreground">
            <WifiOffIcon className="size-3" />
            Offline
          </Badge>
        )
      }
      footer={
        state?.mag_ref
          ? `max ${(state.mag_ref / 1e3).toFixed(1)} kV` +
            (state.ang_ref !== null
              ? ` · mean angle ${((state.ang_ref * 180) / Math.PI).toFixed(1)}°`
              : '')
          : undefined
      }
    >
      <div className={compact ? 'flex items-center gap-3' : 'space-y-3'}>
        <PhasorDial
          phasors={state?.phasors ?? []}
          magRef={state?.mag_ref ?? null}
          angRef={state?.ang_ref ?? null}
          equalLengths={equalLengths}
          rotateToMean={rotateToMean}
          size={compact ? 190 : 420}
          colorOf={colorOf}
          showLabels={showLabels}
        />
        <div
          className={
            compact
              ? 'flex min-w-0 flex-col items-start gap-1.5'
              : 'flex flex-wrap items-center justify-center gap-2'
          }
        >
          <Button
            size={compact ? 'xs' : 'sm'}
            variant={equalLengths ? 'default' : 'outline'}
            onClick={() => setEqualLengths((v) => !v)}
          >
            Equal lengths
          </Button>
          <Button
            size={compact ? 'xs' : 'sm'}
            variant={rotateToMean ? 'default' : 'outline'}
            onClick={() => setRotateToMean((v) => !v)}
          >
            Rotate to mean
          </Button>
          {/* Station names fit only on the full-size dial. */}
          {!compact && (
            <Button
              size="sm"
              variant={showLabels ? 'default' : 'outline'}
              onClick={() => setShowLabels((v) => !v)}
            >
              Labels
            </Button>
          )}
          {colorKey.length > 1 &&
            colorKey.map((item) => (
              <span
                key={item.label}
                className="flex items-center gap-1.5 text-xs text-muted-foreground"
              >
                <span
                  className="size-2 rounded-full ring-1 ring-foreground/20"
                  style={{ background: item.color }}
                />
                {item.label}
              </span>
            ))}
        </div>
      </div>
    </Panel>
  )
}
