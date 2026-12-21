import assert from 'node:assert/strict'
import { test } from 'node:test'

import { xRange } from './xRange.ts'

const T = Date.UTC(2025, 9, 2) / 1000
const SPAN = 30
const full = Array.from({ length: 1500 }, (_, i) => T + i / 50)
const newest = full[full.length - 1]

test('the window is its whole length back from the newest sample', () => {
  assert.deepEqual(xRange(full, SPAN, T, newest), [newest - SPAN, newest])
  assert.deepEqual(xRange([T, T + 0.02], SPAN, T, T + 0.02), [T + 0.02 - SPAN, T + 0.02])
})

test('one sample is at the right edge, not at the start of a range uPlot made up', () => {
  // uPlot widens a single instant by 86,400,000 s: a thousand days.
  const widened = T + 86_400_000
  assert.deepEqual(xRange([T], SPAN, T, widened), [T - SPAN, T])
  assert.deepEqual(xRange([T, T], SPAN, T, widened), [T - SPAN, T])
})

test('a range the viewer dragged is kept, and kept again on a redraw', () => {
  assert.deepEqual(xRange(full, SPAN, T + 10, T + 12), [T + 10, T + 12])
  assert.deepEqual(xRange(full, SPAN, T + 10, newest), [T + 10, newest])
  assert.deepEqual(xRange(full, SPAN, newest - SPAN, newest), [newest - SPAN, newest])
})

test('with no samples, or no known length, the range is uPlot\'s', () => {
  assert.deepEqual(xRange([], SPAN, 1, 2), [1, 2])
  assert.deepEqual(xRange(full, null, T, newest), [T, newest])
})
