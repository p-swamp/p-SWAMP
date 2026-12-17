import assert from 'node:assert/strict'
import { test } from 'node:test'

import { appendSamples, gapFor } from './appendSamples.ts'

const empty = (channels: number) => ({ t: [] as number[], series: Array.from({ length: channels }, () => [] as (number | null)[]) })

test('samples an interval apart are joined', () => {
  const buffer = empty(2)
  appendSamples(buffer, [10, 10.02], [[50, 50.1], [49, null]], gapFor(50))
  appendSamples(buffer, [10.04], [[50.2], [49.2]], gapFor(50))
  assert.deepEqual(buffer, { t: [10, 10.02, 10.04], series: [[50, 50.1, 50.2], [49, null, 49.2]] })
})

test('an outage breaks the line, within a message and between two', () => {
  const buffer = empty(1)
  appendSamples(buffer, [10, 12], [[50, 51]], gapFor(50))
  appendSamples(buffer, [16], [[52]], gapFor(50))
  assert.deepEqual(buffer, { t: [10, 11, 12, 14, 16], series: [[50, null, 51, null, 52]] })
})

test('a slow stream is not one long gap', () => {
  assert.equal(gapFor(1), 2.5)
  assert.equal(gapFor(50), 0.2)
  assert.equal(gapFor(null), 0.2)
})
