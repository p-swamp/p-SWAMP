import { useCallback } from 'react'

import type { Wire } from '@/api/wire'
import { useServerSocket } from '@/hooks/useServerSocket'
import { fireCommand, postCommand } from '@/lib/commands'
import { ISLANDING_DETECTION_WS_PATH, PLAYER_API_PATH } from '@/lib/servers'

/** What the server pushes, generated from the model in
 *  app/server-python/src/islanding-detection/api.py. */
export type IslandingDetectionState = Wire['IslandingDetectionState']

export function useIslandingDetectionSocket() {
  const { message, status, connected } = useServerSocket<IslandingDetectionState>(ISLANDING_DETECTION_WS_PATH)
  /** The page reads the same run as this browser's grid monitor, so the
   *  monitor's player command switches both. */
  const switchSource = useCallback(
    (name: string) => fireCommand('player', postCommand(`${PLAYER_API_PATH}/source`, { body: { name } })),
    [],
  )
  return { state: message, status, connected, switchSource }
}
