import assert from 'node:assert/strict'
import { test } from 'node:test'

import { activeMeasurement } from './activeMeasurement.ts'

test('the chosen measurement, while there is one', () => {
  assert.equal(activeMeasurement('V_Magnitude', ['f', 'V_Magnitude']), 'V_Magnitude')
})

test('the first there is, when the chosen one is not on this source', () => {
  assert.equal(activeMeasurement('V_Magnitude', ['f', 'df']), 'f')
  assert.equal(activeMeasurement('f', []), 'f')
})
