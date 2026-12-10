import assert from 'node:assert/strict'
import { test } from 'node:test'

import { stepToEvent, timelineEvents } from './timeline.ts'

const WINDOW = 30

const ALARM = {
  t_start: 100,
  t_end: 200,
  events: [
    { t: 100, type: 'init', message: 'Island formed' },
    { t: 150, type: 'acknowledge', message: '' },
    { t: 200, type: 'not_critical', message: 'Grid whole again' },
    { t: 250, type: 'user_message', message: 'a breaker failed' },
  ],
}
const OUTAGES = [
  { t: 98, kind: 'disconnect' as const, branches: ['Alpha-Gamma', 'Beta-Gamma'], stations: [] },
  { t: 210, kind: 'connect' as const, branches: [], stations: ['Gamma_400'] },
]

test('the events are oldest first: the alarm, its actions and the outages', () => {
  const events = timelineEvents(ALARM, OUTAGES)
  assert.deepEqual(
    events.map((e) => [e.t, e.kind, e.label]),
    [
      [98, 'disconnect', 'Out: Alpha-Gamma, Beta-Gamma'],
      [100, 'alarm-start', 'Alarm raised'],
      [150, 'action', 'Acknowledged'],
      [200, 'alarm-end', 'Alarm cleared'],
      [210, 'connect', 'Back: Gamma_400'],
      [250, 'action', 'Note: a breaker failed (after it cleared)'],
    ],
  )
})

test('an action is during the alarm until it clears, and after that post-fault', () => {
  const phases = timelineEvents(ALARM, []).flatMap((e) => (e.kind === 'action' ? [e.phase] : []))
  assert.deepEqual(phases, ['active', 'cleared'])
  const open = timelineEvents({ ...ALARM, t_end: null }, []).flatMap((e) => (e.kind === 'action' ? [e.phase] : []))
  assert.deepEqual(open, ['active', 'active'])
})

test('with no alarm open there are only the outages', () => {
  assert.deepEqual(timelineEvents(null, OUTAGES).map((e) => e.kind), ['disconnect', 'connect'])
})

test('a step goes to the next or the previous event, at the beginning of the window', () => {
  const events = timelineEvents(ALARM, OUTAGES)
  assert.equal(stepToEvent(events, 0, 1, WINDOW), 98 + WINDOW)
  // At an event, the next one is the one after it, and the previous the one before.
  assert.equal(stepToEvent(events, 150 + WINDOW, 1, WINDOW), 200 + WINDOW)
  assert.equal(stepToEvent(events, 150 + WINDOW, -1, WINDOW), 100 + WINDOW)
  assert.equal(stepToEvent(events, 1000, 1, WINDOW), null)
  assert.equal(stepToEvent(events, 0, -1, WINDOW), null)
})
