import type { ReactNode } from 'react'

import { cn } from '@/lib/utils'

import { useDashboardPlacement } from './dashboardPlacement'

/**
 * How a dashboard lays out its docks: side by side under the map (`columns`
 * of them from `lg` up, or three from `xl` when `wide`), one above the other
 * in the column beside it. A dock that should span the row (an open alarm)
 * takes `col-span-full`, which is harmless in the column.
 */
export function DashboardGrid({
  wide = false,
  children,
}: {
  /** Room for a third column under the map on a wide screen. */
  wide?: boolean
  children: ReactNode
}) {
  const placement = useDashboardPlacement()
  return (
    <div
      className={cn(
        'grid min-w-0 gap-1.5',
        placement === 'under' && 'lg:grid-cols-2',
        placement === 'under' && wide && 'xl:grid-cols-3',
      )}
    >
      {children}
    </div>
  )
}
