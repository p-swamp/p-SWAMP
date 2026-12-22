import assert from 'node:assert/strict'
import { test } from 'node:test'

import { bandPath, contains, endsAtNow, envelope, overviewSpan } from './overview.ts'

const NOW = 10_000

test("an open alarm's span runs from a minute before it to a minute after it", () => {
  assert.deepEqual(overviewSpan(5000, { t_start: 4000, t_end: 4300 }, NOW), { start: 3940, end: 4360 })
})

test('an alarm not yet over runs to now, and no span runs past now', () => {
  assert.deepEqual(overviewSpan(9000, { t_start: 8000, t_end: null }, NOW), { start: 7940, end: NOW })
  assert.deepEqual(overviewSpan(9900, null, NOW), { start: 9300, end: NOW })
})

test('with no alarm the span is around the playhead', () => {
  const span = overviewSpan(5000, null, NOW)
  assert.deepEqual(span, { start: 4400, end: 5300 })
  assert.ok(contains(span, 5000) && !contains(span, 5301))
})

test('the band is the least low and the greatest high of every channel', () => {
  const band = envelope({
    t: [0, 1, 2, null],
    low: [[49.9, null, 50], [50.1, 49.5, null]],
    high: [[50.2, null, 50.1], [50.3, 50.4, null]],
  })
  assert.deepEqual(band, { t: [0, 1, 2], low: [49.9, 49.5, 50], high: [50.3, 50.4, 50.1] })
})

test('a full-rate reply is its own band', () => {
  assert.deepEqual(envelope({ t: [0, 1], series: [[50, 51], [49, null]] }), {
    t: [0, 1],
    low: [49, 51],
    high: [50, 51],
  })
})

test('the path runs along the highs and back along the lows, inside the box', () => {
  const path = bandPath({ t: [0, 10], low: [49, 49], high: [51, 51] }, { start: 0, end: 10 }, 100, 20)
  assert.match(path, /^M0\.0,[\d.]+L100\.0,[\d.]+L100\.0,[\d.]+L0\.0,[\d.]+Z$/)
  for (const y of path.match(/,([\d.]+)/g)!.map((s) => Number(s.slice(1)))) assert.ok(y >= 0 && y <= 20)
  assert.equal(bandPath({ t: [], low: [], high: [] }, { start: 0, end: 1 }, 100, 20), '')
})

test('a span cut short by now grows; one that ended does not', () => {
  assert.ok(endsAtNow(9000, { t_start: 8000, t_end: null }, NOW)) // an open alarm
  assert.ok(endsAtNow(9900, null, NOW)) // the playhead near the present
  assert.ok(endsAtNow(9000, { t_start: 8000, t_end: 9950 }, NOW)) // ended, but its margin is still to come
  assert.ok(!endsAtNow(5000, { t_start: 4000, t_end: 4300 }, NOW))
  assert.ok(!endsAtNow(5000, null, NOW))
})
