import assert from 'node:assert/strict'
import { test } from 'node:test'

import { findAlarm } from './findAlarm.ts'

const listed = [{ uuid: 'a', n: 1 }]
const recorded = [{ uuid: 'a', n: 2 }, { uuid: 'old', n: 3 }]

test("the list's alarm wins, and is acted on", () => {
  assert.deepEqual(findAlarm('a', listed, recorded, false), { alarm: { uuid: 'a', n: 1 }, live: true })
})

test('one only the history holds is found there, read only', () => {
  assert.deepEqual(findAlarm('old', listed, recorded, false), { alarm: { uuid: 'old', n: 3 }, live: false })
})

test("a replay's alarms are its own: the live history is not looked in", () => {
  assert.equal(findAlarm('old', listed, recorded, true), null)
})

test('no id, or one nobody holds, finds nothing', () => {
  assert.equal(findAlarm(null, listed, recorded, false), null)
  assert.equal(findAlarm('nope', undefined, recorded, false), null)
})
