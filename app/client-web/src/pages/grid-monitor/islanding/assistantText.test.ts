import assert from 'node:assert/strict'
import { test } from 'node:test'

import { firstSentence } from './assistantText.ts'

test('the first sentence ends at its full stop', () => {
  assert.equal(
    firstSentence(' Gamma is islanded. Check the two lines into it. '),
    'Gamma is islanded.',
  )
})

test('a decimal point does not end a sentence', () => {
  assert.equal(
    firstSentence('The island runs at 50.12 Hz, the main system at 49.98 Hz! Watch it.'),
    'The island runs at 50.12 Hz, the main system at 49.98 Hz!',
  )
})

test('a sentence still being written is all of the text', () => {
  assert.equal(firstSentence('Two lines into Gamma are'), 'Two lines into Gamma are')
  assert.equal(firstSentence(''), '')
})
