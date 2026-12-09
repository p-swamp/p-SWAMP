import assert from 'node:assert/strict'
import { test } from 'node:test'

import { alarmBounds, historyRows, stitch } from './alarmWindow.ts'

test('a full-rate reply is its rows', () => {
  const rows = historyRows({ t: [1, 2], series: [[50, 50.1]] })
  assert.deepEqual(rows, { t: [1, 2], series: [[50, 50.1]] })
})

test('a thinned reply is drawn as its envelope', () => {
  const rows = historyRows({ t: [0, 2], bucket_s: 2, low: [[49.9, 49.8]], high: [[50.1, 50.2]] })
  assert.deepEqual(rows, { t: [0, 1, 2, 3], series: [[49.9, 50.1, 49.8, 50.2]] })
})

test('an open alarm has no end; an ended one a minute past it', () => {
  assert.deepEqual(alarmBounds({ t_start: 100, t_end: null }), { start: 40, end: Infinity })
  assert.deepEqual(alarmBounds({ t_start: 100, t_end: 200 }), { start: 40, end: 260 })
})

test('the recording fills in up to where live starts, and live wins where both are', () => {
  const recorded = { t: [10, 20, 30, 40], series: [[1, 2, 3, 4]] }
  const live = { t: [30, 31, 32], series: [[30, 31, 32]] }
  const rows = stitch(recorded, live, { start: 0, end: Infinity }, 15)
  assert.deepEqual(rows, { t: [10, 20, 30, 31, 32], series: [[1, 2, 30, 31, 32]] })
})

test('the window starts before the alarm and stops after it ended', () => {
  const recorded = { t: [10, 20, 30], series: [[1, 2, 3]] }
  const live = { t: [40, 50], series: [[4, 5]] }
  const rows = stitch(recorded, live, { start: 15, end: 45 }, 15)
  assert.deepEqual(rows, { t: [20, 30, 40], series: [[2, 3, 4]] })
})

test('a stretch neither has is a gap, not a line across it', () => {
  const recorded = { t: [10, 11], series: [[1, 2]] }
  const live = { t: [40, 41], series: [[4, 5]] }
  const rows = stitch(recorded, live, { start: 0, end: Infinity }, 5)
  assert.deepEqual(rows, { t: [10, 11, 25.5, 40, 41], series: [[1, 2, null, 4, 5]] })
})

test('nothing live yet: the recording alone', () => {
  const recorded = { t: [10, 11], series: [[1, 2]] }
  const rows = stitch(recorded, { t: [], series: [[]] }, { start: 0, end: Infinity }, 5)
  assert.deepEqual(rows, recorded)
})

test('different channels are not stitched', () => {
  assert.equal(stitch({ t: [], series: [[], []] }, { t: [], series: [[]] }, { start: 0, end: 1 }, 1), null)
})
