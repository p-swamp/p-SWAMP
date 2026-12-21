import assert from 'node:assert/strict'
import { test } from 'node:test'

import { LOCAL_CLOCK, LOCAL_DATED_CLOCK, UTC_CLOCK, utcTicks } from './clock.ts'

const t = Date.parse('2025-10-02T00:00:10Z') / 1000

test('a replay is in UTC with its date, as the player is', () => {
  assert.equal(UTC_CLOCK.at(t), '2025-10-02 00:00:10')
  assert.equal(UTC_CLOCK.heading('Time'), 'Time (UTC)')
})

test('a span says the date once, unless it crosses midnight', () => {
  assert.equal(UTC_CLOCK.between(t, t + 60), '2025-10-02 00:00:10 – 00:01:10')
  assert.equal(UTC_CLOCK.between(t - 60, t), '2025-10-01 23:59:10 – 2025-10-02 00:00:10')
  assert.equal(UTC_CLOCK.between(t, null), '2025-10-02 00:00:10')
})

test('the live grid is in the time of day where the viewer is', () => {
  const local = new Date(t * 1000).toLocaleTimeString(undefined, { hour12: false })
  assert.equal(LOCAL_CLOCK.at(t), local)
  assert.equal(LOCAL_CLOCK.between(t, t), `${local} – ${local}`)
  assert.equal(LOCAL_CLOCK.heading('Time'), 'Time')
})

test("a chart's ticks carry the date once, and milliseconds only when zoomed in", () => {
  assert.deepEqual(utcTicks([t, t + 5], 5), ['00:00:10\n2025-10-02 UTC', '00:00:15'])
  assert.deepEqual(utcTicks([t, t + 0.1], 0.1), ['00:00:10.000\n2025-10-02 UTC', '00:00:10.100'])
})

test("the alarm history is in the viewer's time of day, with its date", () => {
  const local = new Date(t * 1000)
  const date = [local.getFullYear(), local.getMonth() + 1, local.getDate()].map((n) => String(n).padStart(2, '0')).join('-')
  const time = local.toLocaleTimeString(undefined, { hour12: false })
  assert.equal(LOCAL_DATED_CLOCK.at(t), `${date} ${time}`)
  assert.equal(LOCAL_DATED_CLOCK.between(t, t), `${date} ${time} – ${time}`)
  assert.equal(LOCAL_DATED_CLOCK.heading('Time'), 'Time')
})
