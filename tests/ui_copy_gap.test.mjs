import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { CONSENT_STRINGS } from '../ui/src/consentStrings.js'
import { STATUS_STRINGS } from '../ui/src/statusStrings.js'

const source = (path) => readFileSync(new URL('../ui/src/' + path, import.meta.url), 'utf8')
const LANGUAGES = ['zh', 'zh-Hant', 'ja', 'en']

test('the three sentences are written in all four languages', () => {
  for (const language of LANGUAGES) {
    assert.ok(STATUS_STRINGS[language].recordingSavedUpTo('14:32').includes('14:32'), language)
    for (const key of ['copyStoppedBanner', 'recordingHeldBanner']) {
      assert.ok(CONSENT_STRINGS[language][key].includes('{app}'), `${language}.${key}`)
    }
  }
})

test('History says how far a recording made from the copy goes, and not when it stopped', () => {
  const history = source('views/History.jsx')
  assert.match(history, /T\(d\.recording_from_copy \? 'recordingSavedUpTo' : 'recordingFirstPartOnly', clock\(d\.recording_stopped_at\)\)/)
})

test('a recording still in memory is said so, on the main window and in History', () => {
  const app = source('App.jsx'), history = source('views/History.jsx')
  assert.match(app, /notSaved === 'held' \? T\('recordingHeldBanner'\)/)
  assert.match(app, /notSaved === 'saved_up_to' \? T\('recordingSavedUpTo', clock\(savedUpTo\)\)/)
  assert.match(app, /T\(m\.held \? 'recordingHeldBanner' :/)
  assert.equal(history.match(/d\.recording_held \? 'recordingHeldBanner'/g)?.length, 2)
})
