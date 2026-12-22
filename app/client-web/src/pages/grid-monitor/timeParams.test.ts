import assert from 'node:assert/strict'
import { test } from 'node:test'

import { fromLocalInput, fromUtcInput, LIVE, parseMonitorTime, toLocalInput, toUtcInput, withMonitorTime } from './timeParams.ts'

const params = (query: string) => new URLSearchParams(query)

test('no time, or one this client cannot show, is live', () => {
  assert.equal(parseMonitorTime(params('')), LIVE)
  assert.equal(parseMonitorTime(params('time=later')), LIVE)
  assert.equal(parseMonitorTime(params('time=past')), LIVE)
  assert.equal(parseMonitorTime(params('time=past&at=yesterday')), LIVE)
})

test('a past time is its playhead, in epoch seconds', () => {
  const time = parseMonitorTime(params('time=past&at=2026-12-09T10:15:30.500Z'))
  assert.deepEqual(time, { mode: 'past', at: Date.UTC(2026, 11, 9, 10, 15, 30, 500) / 1000 })
})

test('the same time parses to the same object, whatever else the params hold', () => {
  const first = parseMonitorTime(params('time=past&at=2026-12-09T10:15:30Z'))
  const again = parseMonitorTime(params('time=past&at=2026-12-09T10:15:30Z&alarm=abc'))
  assert.equal(first, again)
  assert.notEqual(parseMonitorTime(params('time=past&at=2026-12-09T10:15:31Z')), first)
})

test('a time written into the params reads back, and keeps the rest', () => {
  const at = Date.UTC(2026, 11, 9, 10, 15, 30, 250) / 1000
  const written = withMonitorTime(params('alarm=abc'), { mode: 'past', at })
  assert.equal(written.get('alarm'), 'abc')
  assert.deepEqual(parseMonitorTime(written), { mode: 'past', at })
  const live = withMonitorTime(written, LIVE)
  assert.equal(live.toString(), 'alarm=abc')
})

test('a typed time reads back as the instant it was written from', () => {
  const at = Date.UTC(2026, 11, 10, 13, 32, 5) / 1000
  assert.match(toLocalInput(at), /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/)
  assert.equal(fromLocalInput(toLocalInput(at)), at)
  assert.equal(fromLocalInput(toLocalInput(at).slice(0, 16)), at - 5) // a browser may leave the seconds out
})

test('what is not a time reads as none', () => {
  assert.equal(fromLocalInput(''), null)
  assert.equal(fromLocalInput('2026-12-10'), null)
  assert.equal(fromLocalInput('2026-12-10T25:00'), null)
})

test('a replay\'s time is typed in UTC', () => {
  const at = Date.UTC(2025, 9, 2, 0, 0, 5) / 1000
  assert.equal(toUtcInput(at), '2025-10-02T00:00:05')
  assert.equal(fromUtcInput('2025-10-02T00:00:05'), at)
  assert.equal(fromUtcInput('2025-10-02T00:00'), at - 5)
  assert.equal(fromUtcInput('2025-10-02'), null)
})
