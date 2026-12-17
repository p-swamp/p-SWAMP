import assert from 'node:assert/strict'
import { test } from 'node:test'

import { type PlayerFlags, playerView } from './playerView.ts'

const recording: PlayerFlags = { mode: 'replay', paused: true, can_seek: true }

test('a paused recording offers every control, and is not playing', () => {
  assert.deepEqual(playerView(recording, true), { live: false, playing: false, controls: true, canSeek: true })
})

test('a recording playing is playing', () => {
  assert.equal(playerView({ ...recording, paused: false }, true).playing, true)
})

test('a live source offers no transport control, and is never playing', () => {
  const live = playerView({ mode: 'live', paused: false, can_seek: false }, true)
  assert.deepEqual(live, { live: true, playing: false, controls: false, canSeek: false })
})

test('a recording that cannot seek still plays, pauses and steps forward', () => {
  const view = playerView({ ...recording, can_seek: false }, true)
  assert.equal(view.controls, true)
  assert.equal(view.canSeek, false)
})

test('nothing applies before the first status', () => {
  assert.deepEqual(playerView(undefined, true), { live: false, playing: false, controls: false, canSeek: false })
})

test('nothing applies while disconnected', () => {
  const view = playerView(recording, false)
  assert.equal(view.controls, false)
  assert.equal(view.canSeek, false)
})
