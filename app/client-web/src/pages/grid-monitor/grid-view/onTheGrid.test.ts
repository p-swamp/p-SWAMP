import assert from 'node:assert/strict'
import { test } from 'node:test'

import { onTheGrid } from './onTheGrid.ts'

const BUSES = ['Alpha_400', 'Beta_400', 'Gamma_400', 'Gamma_132']

test('a replay with one station on the grid is drawn on it', () => {
  assert.equal(onTheGrid(['3000', ' Beta_400 '], BUSES), true)
})

test('a replay with none of its stations on the grid is not', () => {
  assert.equal(onTheGrid(['3000', '3020', '5300'], BUSES), false)
})

test('no station known yet is undecided', () => {
  assert.equal(onTheGrid([], BUSES), null)
})
