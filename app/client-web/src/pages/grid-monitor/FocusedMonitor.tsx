import type { ReactNode } from 'react'

import { MonitorTimeData } from './MonitorTimeData'
import { PlayerBar } from './player/PlayerBar'
import { PlayerData } from './player/PlayerData'

/**
 * A focused route's frame (`App.tsx`): one panel full size, under the player's
 * bar. The player holds this browser's run here as in the shell, so a replay
 * goes on, and the bar says what the panel shows.
 */
export function FocusedMonitor({ children }: { children: ReactNode }) {
  return (
    <PlayerData>
      <MonitorTimeData>
        <div className="flex w-full flex-col items-center gap-3">
          <PlayerBar className="w-full max-w-5xl" />
          {children}
        </div>
      </MonitorTimeData>
    </PlayerData>
  )
}
