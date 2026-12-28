import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { chipLabelKey, reassigned } from '../ui/src/liveStatus.js'
import { CAPTURE_STRINGS } from '../ui/src/captureStrings.js'

const source = (path) => readFileSync(new URL('../ui/src/' + path, import.meta.url), 'utf8')

test('a line the service is unsure about is never shown as the user', () => {
  assert.equal(chipLabelKey(0, true), 'unsureSpeaker')
  assert.equal(chipLabelKey(-1, true), 'unsureSpeaker')
  assert.equal(chipLabelKey(-1, false), 'me')
  assert.equal(chipLabelKey(3, false), null)
})

test('its words are the ones the export writes, in every language', () => {
  const service = readFileSync(new URL('../app/config.py', import.meta.url), 'utf8')
  for (const lang of ['zh', 'zh-Hant', 'ja', 'en']) {
    const word = CAPTURE_STRINGS[lang].unsureSpeaker
    assert.ok(word, lang)
    assert.ok(service.includes(`"${word}"`), `${lang} ${word}`)
  }
})

test('once a person says who spoke, the line is no longer unsure', () => {
  const line = { uid: 7, spk: 0, unsure: true, name: 'Speaker unsure', text: 'x' }
  assert.deepEqual(reassigned(line, { uid: 7, spk: 2, name: 'Ken', named: true }),
    { uid: 7, spk: 2, unsure: false, name: 'Ken', named: true, text: 'x' })
})

test('every place that shows who spoke passes on that the line is unsure', () => {
  for (const path of ['components/Transcript.jsx', 'components/InterventionCard.jsx', 'views/History.jsx'])
    assert.match(source(path), /<SpeakerChip [^>]*unsure=\{u\.unsure\}/, path)
  assert.match(source('views/History.jsx'), /unsure: !!u\.unsure/)
  assert.match(source('App.jsx'), /reassigned\(x, ev\)/)
})
