import { useServerSocket } from '@/hooks/useServerSocket'
import { OSCILLATIONS_WS_PATH } from '@/lib/servers'
import type { Wire } from '@/api/wire'

/** One mode of the mode bank, with its mode shape over `stations`. */
export type OscillationMode = Wire['OscillationMode']

/** The N4SID estimates of the bank's horizon, as columns. */
export type OscillationEstimates = Wire['OscillationEstimates']

export type OscillationState = Wire['OscillationState'] | null

/** The oscillations socket: the mode bank and the N4SID estimates it clusters,
 *  about once a second. Only this panel reads it, so it is a hook of its own
 *  rather than a provider (as `app-status/` is). */
export function useOscillationsSocket() {
  const { message, status, connected } =
    useServerSocket<Wire['OscillationState']>(OSCILLATIONS_WS_PATH)

  return { state: message as OscillationState, status, connected }
}
