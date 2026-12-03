import assert from 'node:assert/strict'
import { test } from 'node:test'

import type { ModeShape } from './groups.ts'
import { GROUP_COLORS, type GroupMemory, stabiliseGroups } from './stableGroups.ts'

function shape(rows: [string, number | null, number | null][]): ModeShape {
  return {
    stations: rows.map(([station]) => station),
    magnitude: rows.map(([, magnitude]) => magnitude),
    angleDeg: rows.map(([, , angle]) => angle),
  }
}

/** Two areas; `lead` is the station of area A that swings most. */
const twoAreas = (lead: 'A1' | 'A2') =>
  shape([
    ['A1', lead === 'A1' ? 1.0 : 0.99, 0],
    ['A2', lead === 'A2' ? 1.0 : 0.99, 2],
    ['B1', 0.8, 180],
    ['B2', 0.7, 178],
  ])

/** Run a sequence of shapes of one mode through the step. */
function run(shapes: ModeShape[], modeId = 7) {
  let memory: GroupMemory | null = null
  return shapes.map((s) => {
    const step = stabiliseGroups(memory, modeId, s)
    memory = step.memory
    return step.groups
  })
}

test('the first update takes the representatives as picked, coloured in palette order', () => {
  const [groups] = run([twoAreas('A1')])
  assert.deepEqual(groups.representatives, ['A1', 'B1'])
  assert.deepEqual(groups.colors, [GROUP_COLORS[0], GROUP_COLORS[1]])
})

test('a representative that flickers between two near-equal stations does not change', () => {
  const steps = run([
    twoAreas('A1'),
    twoAreas('A2'),
    twoAreas('A1'),
    twoAreas('A2'),
    twoAreas('A1'),
  ])
  for (const groups of steps) {
    assert.deepEqual(groups.representatives, ['A1', 'B1'])
    assert.deepEqual(groups.colors, [GROUP_COLORS[0], GROUP_COLORS[1]])
  }
})

test('a change that holds for three updates is taken, and the representative that stays keeps its colour', () => {
  const steps = run([twoAreas('A1'), twoAreas('A2'), twoAreas('A2'), twoAreas('A2')])
  assert.deepEqual(steps[2].representatives, ['A1', 'B1'])
  assert.deepEqual(steps[3].representatives, ['A2', 'B1'])
  // B1 stayed: still red. A2 took the colour A1 left free.
  assert.equal(steps[3].colors[1], GROUP_COLORS[1])
  assert.equal(steps[3].colors[0], GROUP_COLORS[0])
})

test('the groups are assigned to the representatives in use, not the fresh pick', () => {
  const steps = run([twoAreas('A1'), twoAreas('A2')])
  assert.equal(steps[1].groupOf.get('A2'), 0)
  assert.equal(steps[1].groupOf.get('B2'), 1)
})

test('a new mode starts over', () => {
  let memory: GroupMemory | null = null
  memory = stabiliseGroups(memory, 1, twoAreas('A1')).memory
  const { groups } = stabiliseGroups(memory, 2, twoAreas('A2'))
  assert.deepEqual(groups.representatives, ['A2', 'B1'])
})

test('representatives no longer estimated are replaced at once', () => {
  const steps = run([
    twoAreas('A1'),
    shape([
      ['A1', null, null],
      ['B1', null, null],
      ['C1', 1.0, 0],
      ['C2', 0.9, 180],
    ]),
  ])
  assert.deepEqual(steps[1].representatives, ['C1', 'C2'])
})

test('a representative that comes back gets its colour back when it is free', () => {
  const threeAreas = (third: boolean) =>
    shape([
      ['A', 1.0, 0],
      ['B', 0.9, 180],
      // Without its own area, C swings with A.
      ['C', third ? 0.9 : 0.95, third ? 90 : 1],
    ])
  const steps = run([
    threeAreas(true),
    threeAreas(false),
    threeAreas(false),
    threeAreas(false),
    threeAreas(true),
    threeAreas(true),
    threeAreas(true),
  ])
  const colourOfC = steps[0].colors[steps[0].representatives.indexOf('C')]
  assert.equal(steps[3].representatives.includes('C'), false)
  const last = steps[6]
  assert.equal(last.representatives.includes('C'), true)
  assert.equal(last.colors[last.representatives.indexOf('C')], colourOfC)
})
