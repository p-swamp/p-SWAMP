import assert from 'node:assert/strict'
import { test } from 'node:test'

import { assignGroups, coherentGroups, type ModeShape, pickRepresentatives } from './groups.ts'

/** A shape from [station, magnitude, angle in degrees] triples. */
function shape(rows: [string, number | null, number | null][]): ModeShape {
  return {
    stations: rows.map(([station]) => station),
    magnitude: rows.map(([, magnitude]) => magnitude),
    angleDeg: rows.map(([, , angle]) => angle),
  }
}

/** Stations by group, for comparing without caring about map order. */
function members(groups: ReturnType<typeof coherentGroups>): string[][] {
  return groups.representatives.map((_, g) =>
    [...groups.groupOf].filter(([, group]) => group === g).map(([station]) => station).sort(),
  )
}

test('two areas swinging against each other make two groups', () => {
  const groups = coherentGroups(
    shape([
      ['A1', 1.0, 0],
      ['A2', 0.9, 8],
      ['A3', 0.8, -5],
      ['B1', 0.85, 178],
      ['B2', 0.7, 185],
    ]),
  )
  assert.deepEqual(groups.representatives, ['A1', 'B1'])
  assert.deepEqual(members(groups), [
    ['A1', 'A2', 'A3'],
    ['B1', 'B2'],
  ])
})

test('three areas make three groups, and no more than three', () => {
  const groups = coherentGroups(
    shape([
      ['A', 1.0, 0],
      ['B', 0.9, 120],
      ['C', 0.9, 240],
      ['D', 0.6, 60],
      ['E', 0.6, 180],
    ]),
  )
  assert.equal(groups.representatives.length, 3)
  assert.equal(groups.representatives[0], 'A')
  // Every station with an estimate is in some group.
  assert.equal(groups.groupOf.size, 5)
})

test('a mode the whole grid swings in together is one group', () => {
  const groups = coherentGroups(
    shape([
      ['A', 1.0, 10],
      ['B', 0.95, 12],
      ['C', 0.9, 8],
    ]),
  )
  assert.deepEqual(groups.representatives, ['A'])
  assert.deepEqual(members(groups), [['A', 'B', 'C']])
})

test('stations that hardly take part form a group of their own', () => {
  // The centre of the plane is far from both areas: the stations near it swing
  // with neither, and would otherwise be lumped in with one.
  const groups = coherentGroups(
    shape([
      ['A', 1.0, 0],
      ['B', 0.9, 180],
      ['Z1', 0.05, 90],
      ['Z2', 0.02, 270],
    ]),
  )
  assert.deepEqual(groups.representatives.slice(0, 2), ['A', 'B'])
  assert.equal(groups.representatives.length, 3)
  assert.equal(groups.groupOf.get('Z1'), groups.groupOf.get('Z2'))
  assert.equal(groups.groupOf.get('Z1'), 2)
})

test('a station never estimated is in no group', () => {
  const groups = coherentGroups(
    shape([
      ['A', 1.0, 0],
      ['B', null, null],
      ['C', 0.9, 175],
    ]),
  )
  assert.equal(groups.groupOf.has('B'), false)
  assert.deepEqual(groups.representatives, ['A', 'C'])
})

test('no estimates, no groups; one estimate, one group', () => {
  assert.deepEqual(coherentGroups(shape([['A', null, null]])).representatives, [])
  assert.deepEqual(coherentGroups(shape([['A', 0.5, 30]])).representatives, ['A'])
})

test('k limits the number of groups', () => {
  const s = shape([
    ['A', 1.0, 0],
    ['B', 0.9, 120],
    ['C', 0.9, 240],
  ])
  assert.deepEqual(pickRepresentatives(s, 1), ['A'])
  assert.equal(pickRepresentatives(s, 2).length, 2)
})

test('ties go to the station listed first', () => {
  const s = shape([
    ['A', 1.0, 0],
    ['B', 1.0, 180],
    ['C', 1.0, 180],
  ])
  assert.deepEqual(pickRepresentatives(s), ['A', 'B'])
})

test('station names are matched trimmed', () => {
  const s = shape([
    [' A ', 1.0, 0],
    ['B', 0.9, 180],
  ])
  const groups = assignGroups(s, ['A', ' B'])
  assert.deepEqual(groups.representatives, ['A', 'B'])
  assert.equal(groups.groupOf.get('A'), 0)
  assert.equal(groups.groupOf.get('B'), 1)
})

test('a representative missing from the shape keeps its index and gets no stations', () => {
  const groups = assignGroups(
    shape([
      ['A', 1.0, 0],
      ['B', 0.9, 180],
    ]),
    ['GONE', 'A', 'B'],
  )
  assert.equal(groups.groupOf.get('A'), 1)
  assert.equal(groups.groupOf.get('B'), 2)
  assert.equal([...groups.groupOf.values()].includes(0), false)
})

test('Nordic44, case B: Helsinki against Malmö, Forsmark and Oskarshamn', () => {
  // Shaped after the 0.68 Hz inter-area mode of modeaveraging's case B
  // (doc/nordi44-oscillation-cases.md): Finland swings against southern
  // Sweden, Norway in between with small amplitudes. Stylised numbers, not a
  // measured shape.
  const groups = coherentGroups(
    shape([
      ['HELSINKI', 1.0, 0],
      ['OULU', 0.75, 6],
      ['MALMO', 0.62, 168],
      ['FORSMARK', 0.55, 175],
      ['OSKARSHAMN', 0.58, 171],
      ['OSLO', 0.12, 120],
      ['BERGEN', 0.1, 140],
    ]),
  )
  assert.deepEqual(groups.representatives.slice(0, 2), ['HELSINKI', 'MALMO'])
  assert.equal(groups.groupOf.get('OULU'), 0)
  for (const station of ['FORSMARK', 'OSKARSHAMN']) {
    assert.equal(groups.groupOf.get(station), 1)
  }
  // Norway hardly takes part, and gets the third group.
  assert.equal(groups.groupOf.get('OSLO'), 2)
  assert.equal(groups.groupOf.get('BERGEN'), 2)
})
