import { Panel } from '../Panel'
import { ModeShapeDial } from './ModeShapeDial'
import { useOscillationsData } from './oscillationsContext'
import type { OscillationMode } from './useOscillationsSocket'

/**
 * The selected mode's shape on a compass: an arrow per station, which
 * stations swing, and against which.
 */
export function ModeShapePanel({ mode }: { mode: OscillationMode | undefined }) {
  const { state, status, connected } = useOscillationsData()
  return (
    <Panel
      title={mode ? `Mode ${mode.id} shape` : 'Mode shape'}
      status={status}
      ready={connected && state !== null}
      minBodyClass="min-h-[240px]"
      footer={
        mode
          ? `${mode.frequency_hz.toFixed(3)} Hz` +
            (mode.damping != null ? ` · damping ${(mode.damping * 100).toFixed(1)} %` : '')
          : undefined
      }
    >
      {mode && state ? (
        <ModeShapeDial mode={mode} stations={state.stations} />
      ) : (
        <p className="p-4 text-center text-xs text-muted-foreground">
          No mode in the bank to show.
        </p>
      )}
    </Panel>
  )
}
