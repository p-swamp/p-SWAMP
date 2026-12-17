import assert from 'node:assert/strict'
import { test } from 'node:test'

import { gridStatus } from './gridStatus.ts'

const system = { index: 0, stations: ['Alpha_400', 'Beta_400'] }
const island = { index: 1, stations: ['Gamma_400'] }

test('a grid nobody has assessed is not intact', () => {
  assert.equal(gridStatus(true, false, undefined), 'not-assessed')
  assert.equal(gridStatus(true, false, [{ index: 0, stations: [] }]), 'not-assessed')
})

test('an assessment says whether the grid is whole', () => {
  assert.equal(gridStatus(true, false, [system]), 'intact')
  assert.equal(gridStatus(true, false, [system, island]), 'islands')
})

test('a lost connection comes before everything, and another grid before its assessment', () => {
  assert.equal(gridStatus(false, true, [system]), 'offline')
  assert.equal(gridStatus(true, true, [system]), 'off-grid')
})
