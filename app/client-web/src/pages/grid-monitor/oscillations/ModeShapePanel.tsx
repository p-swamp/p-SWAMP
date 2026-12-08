import { useCallback, useState } from 'react'

import { Button } from '@/components/ui/button'

import { Panel } from '../Panel'
import { ModeShapeDial } from './ModeShapeDial'
import { useOscillationsData } from './oscillationsContext'
import type { StableGroups } from './stableGroups'
import type { OscillationMode } from './useOscillationsSocket'

/**
 * The selected mode's shape on a compass: an arrow per station, which
 * stations swing, and against which. Each arrow is in its station's coherent
 * group colour, as on the map and in the traces; the station names can be
 * hidden.
 */
export function ModeShapePanel({
  mode,
  groups,
}: {
  mode: OscillationMode | undefined
  groups: StableGroups | null
}) {
  const { state, status, connected } = useOscillationsData()
  const [labels, setLabels] = useState(true)
  const colorOf = useCallback(
    (station: string) => {
      const group = groups?.groupOf.get(station.trim())
      return groups && group !== undefined ? groups.colors[group] : '#808080'
    },
    [groups],
  )
  return (
    <Panel
      title={mode ? `Mode ${mode.id} shape` : 'Mode shape'}
      status={status}
      ready={connected && state !== null}
      minBodyClass="min-h-[240px]"
      actions={
        <Button
          size="xs"
          variant={labels ? 'default' : 'outline'}
          aria-pressed={labels}
          onClick={() => setLabels((on) => !on)}
        >
          Labels
        </Button>
      }
      footer={
        mode
          ? `${mode.frequency_hz.toFixed(3)} Hz` +
            (mode.damping != null ? ` · damping ${(mode.damping * 100).toFixed(1)} %` : '')
          : undefined
      }
    >
      {mode && state ? (
        <ModeShapeDial
          mode={mode}
          stations={state.stations}
          colorOf={groups ? colorOf : undefined}
          showLabels={labels}
        />
      ) : (
        <p className="p-4 text-center text-xs text-muted-foreground">
          No mode in the bank to show.
        </p>
      )}
    </Panel>
  )
}
