import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  type AlarmMark,
  alarmMarks,
  bandPath,
  contains,
  DEFAULT_WIDTH,
  endsAtNow,
  envelope,
  type OverviewView,
  overviewSpan,
  pan,
  widthAround,
  widthLabel,
} from './overview.ts'

const NOW = 10_000
const ALARM: OverviewView = { kind: 'alarm' }
const RECORDED: OverviewView = { kind: 'recorded' }

test("an open alarm's span runs from a minute before it to a minute after it", () => {
  assert.deepEqual(overviewSpan(ALARM, 5000, { t_start: 4000, t_end: 4300 }, NOW, null), { start: 3940, end: 4360 })
})

test('an alarm not yet over runs to now, and no span runs past now', () => {
  assert.deepEqual(overviewSpan(ALARM, 9000, { t_start: 8000, t_end: null }, NOW, null), { start: 7940, end: NOW })
  assert.deepEqual(overviewSpan(widthAround(9900, 900), 9900, null, NOW, null), { start: NOW - 900, end: NOW })
})

test('a width runs two thirds before the playhead and one third after', () => {
  const span = overviewSpan(widthAround(5000, 900), 5000, null, NOW, null)
  assert.deepEqual(span, { start: 4400, end: 5300 })
  assert.ok(contains(span, 5000) && !contains(span, 5301))
})

test('an alarm view with no alarm, or a recorded one with nothing recorded, is the default width', () => {
  const fallback = overviewSpan(widthAround(5000, DEFAULT_WIDTH), 5000, null, NOW, null)
  assert.deepEqual(overviewSpan(ALARM, 5000, null, NOW, null), fallback)
  assert.deepEqual(overviewSpan(RECORDED, 5000, null, NOW, { start: null, end: null }), fallback)
})

test('everything recorded runs from the first frame to now', () => {
  assert.deepEqual(overviewSpan(RECORDED, 5000, null, NOW, { start: 1000, end: 9990 }), { start: 1000, end: NOW })
})

test('a pan moves by a share of the width, and never past now', () => {
  const span = { start: 4000, end: 5000 }
  assert.deepEqual(pan(span, -0.5, NOW), { kind: 'width', seconds: 1000, end: 4500 })
  assert.deepEqual(pan({ start: 9000, end: 9800 }, 0.5, NOW), { kind: 'width', seconds: 800, end: NOW })
})

test('widths read as minutes, then hours', () => {
  assert.equal(widthLabel(300), '5 min')
  assert.equal(widthLabel(6 * 3600), '6 h')
})

test('the band is the least low and the greatest high of every channel', () => {
  const band = envelope({
    t: [0, 1, 2, null],
    low: [[49.9, null, 50], [50.1, 49.5, null]],
    high: [[50.2, null, 50.1], [50.3, 50.4, null]],
  })
  assert.deepEqual(band, { t: [0, 1, 2], low: [49.9, 49.5, 50], high: [50.3, 50.4, 50.1], step: 0.02 })
})

test('a full-rate reply is its own band', () => {
  assert.deepEqual(envelope({ t: [0, 1], series: [[50, 51], [49, null]] }), {
    t: [0, 1],
    low: [49, 51],
    high: [50, 51],
    step: 0.02,
  })
})

test('the path runs along the highs and back along the lows, inside the box', () => {
  const path = bandPath({ t: [0, 10], low: [49, 49], high: [51, 51], step: 10 }, { start: 0, end: 10 }, 100, 20)
  assert.match(path, /^M0\.0,[\d.]+L100\.0,[\d.]+L100\.0,[\d.]+L0\.0,[\d.]+Z$/)
  for (const y of path.match(/,([\d.]+)/g)!.map((s) => Number(s.slice(1)))) assert.ok(y >= 0 && y <= 20)
  assert.equal(bandPath({ t: [], low: [], high: [], step: 1 }, { start: 0, end: 1 }, 100, 20), '')
})

test('a gap in the recording is a gap in the band', () => {
  const band = envelope({ bucket_s: 1, t: [0, 1, 2, 10, 11], series: [[50, 50, 50, 50, 50]] })
  assert.equal(band.step, 1)
  assert.equal(bandPath(band, { start: 0, end: 11 }, 110, 20).match(/M/g)!.length, 2)
})

test('a span cut short by now grows; one that ended does not', () => {
  assert.ok(endsAtNow(ALARM, 9000, { t_start: 8000, t_end: null }, NOW, null)) // an open alarm
  assert.ok(endsAtNow(widthAround(9900, 900), 9900, null, NOW, null)) // the playhead near the present
  assert.ok(endsAtNow(ALARM, 9000, { t_start: 8000, t_end: 9950 }, NOW, null)) // ended, but its margin is still to come
  assert.ok(endsAtNow(RECORDED, 5000, null, NOW, { start: 1000, end: 9990 }))
  assert.ok(!endsAtNow(ALARM, 5000, { t_start: 4000, t_end: 4300 }, NOW, null))
  assert.ok(!endsAtNow(widthAround(5000, 900), 5000, null, NOW, null))
})

const mark = (uuid: string, t_start: number, t_end: number | null, status = 'unseen'): AlarmMark => ({
  uuid,
  app_name: 'islanding-detection',
  dashboard: 'islanding',
  t_start,
  t_end,
  status,
})

test('an alarm is marked once, as the live list has it', () => {
  const marks = alarmMarks([mark('a', 100, 200), mark('b', 300, 400)], [mark('b', 300, 400, 'acknowledged')], {
    start: 0,
    end: 1000,
  })
  assert.deepEqual(marks.map((m) => [m.uuid, m.status]), [['a', 'unseen'], ['b', 'acknowledged']])
})

test('only the alarms that overlap the span are marked, oldest first; one not over runs to now', () => {
  const marks = alarmMarks(
    [mark('late', 900, 950), mark('before', 10, 50), mark('across', 50, 150), mark('open', 20, null)],
    [],
    { start: 100, end: 800 },
  )
  assert.deepEqual(marks.map((m) => m.uuid), ['open', 'across'])
})
