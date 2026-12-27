import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { copyFetched } from '../ui/src/copyText.js'
import { STATUS_STRINGS } from '../ui/src/statusStrings.js'

class Item { constructor(parts) { this.parts = parts } }
const took = async (item) => (await item.parts['text/plain']).text()

test('the clipboard is handed the promise of the text from the press', async () => {
  let written = null, calls = 0
  const clipboard = { write: async ([item]) => { calls++; written = await took(item) }, writeText: async () => assert.fail('not needed') }
  assert.equal(await copyFetched(Promise.resolve('一つ目\n二つ目'), clipboard, Item), true)
  assert.deepEqual([written, calls], ['一つ目\n二つ目', 1])
})

test('where a promise is not taken, or there is no ClipboardItem, the plain way is used', async () => {
  let written = null
  const writeText = async (text) => { written = text }
  assert.equal(await copyFetched(Promise.resolve('a'), { write: async () => { throw new TypeError() }, writeText }, Item), true)
  assert.equal(written, 'a')
  assert.equal(await copyFetched(Promise.resolve('b'), { writeText }, undefined), true)
  assert.equal(written, 'b')
})

test('a clipboard that will not take it, or text that did not come, is said to have failed', async () => {
  const refuse = async () => { throw new Error('not allowed') }
  assert.equal(await copyFetched(Promise.resolve('a'), { write: refuse, writeText: refuse }, Item), false)
  assert.equal(await copyFetched(Promise.reject(new Error('nothing')), { writeText: async () => {} }, undefined), false)
  assert.equal(await copyFetched(Promise.resolve('a'), undefined, undefined), false)
})

test('every new sentence is written in all four languages', () => {
  const keys = ['diskLowIdle', 'diskLow', 'diskRecordingStopped', 'diskNotRecording', 'diskTextSaved', 'diskFullStart',
    'copyAllText', 'copiedAllText', 'copyNothing', 'copyTextFailed', 'copyByHand', 'diskRecordedSaved', 'recordingFirstPartOnly']
  for (const language of ['zh', 'zh-Hant', 'ja', 'en']) {
    for (const key of keys) assert.ok(STATUS_STRINGS[language][key], `${language}.${key}`)
  }
})

test('the disk notice leaves room for the alert card floating over the top right', () => {
  const css = readFileSync(new URL('../ui/src/styles.css', import.meta.url), 'utf8')
  const rule = css.split('\n').find((line) => line.startsWith('.live-notice[data-notice="mic"]'))
  for (const notice of ['unsaved', 'disk-low']) assert.ok(rule.includes(`[data-notice="${notice}"]`), notice)
})
