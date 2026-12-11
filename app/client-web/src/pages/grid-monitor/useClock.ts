import { useEffect, useState } from 'react'

/**
 * Now, in epoch seconds, moved on every `seconds` for as long as it has not
 * passed `until`: a span that ends at now grows in steps while it is watched,
 * and one that ended stops the clock. In steps, not every render: each new
 * now is a new span to fetch.
 */
export function useClock(until: number, seconds: number): number {
  const [now, setNow] = useState(() => Date.now() / 1000)
  const running = now <= until
  useEffect(() => {
    if (!running) return
    const timer = setInterval(() => setNow(Date.now() / 1000), seconds * 1000)
    return () => clearInterval(timer)
  }, [running, seconds])
  return now
}
