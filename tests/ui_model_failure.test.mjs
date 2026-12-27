import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { modelFailedKey } from '../ui/src/liveStatus.js'
import { STATUS_STRINGS } from '../ui/src/statusStrings.js'

const source = (path) => readFileSync(new URL('../ui/src/' + path, import.meta.url), 'utf8')
const said = (language, reason) => STATUS_STRINGS[language][modelFailedKey(reason)]

const NETWORK = { zh: /网络/, 'zh-Hant': /網路/, ja: /ネットワーク/, en: /connection|network/i }
const AGAIN = { zh: /重新下载也没有用/, 'zh-Hant': /重新下載也沒有用/, ja: /ダウンロードし直しても解決しません/, en: /downloading them again won.t help/ }
const MEMORY = { zh: /可能是内存不够/, 'zh-Hant': /可能是記憶體不足/, ja: /メモリが足りない可能性/, en: /may be low on memory/ }

test('a download that failed: the network and the disk are named, and retry fetches', () => {
  assert.equal(modelFailedKey('download'), 'modelFailed_download')
  for (const [language, network] of Object.entries(NETWORK)) {
    assert.match(said(language, 'download'), network, language)
    assert.doesNotMatch(said(language, 'download'), AGAIN[language], language)
  }
})

test('a load that failed: no network, downloading again does not help, memory only as a maybe', () => {
  assert.equal(modelFailedKey('load'), 'modelFailed_load')
  for (const [language, network] of Object.entries(NETWORK)) {
    assert.doesNotMatch(said(language, 'load'), network, language)
    assert.match(said(language, 'load'), AGAIN[language], language)
    assert.match(said(language, 'load'), MEMORY[language], language)
    assert.ok(said(language, 'load').includes('{app}'), language)
  }
})

test('where the reason is not known, none is guessed', () => {
  for (const reason of ['', undefined, null, 'other']) assert.equal(modelFailedKey(reason), 'modelFailed')
  for (const [language, network] of Object.entries(NETWORK)) {
    for (const key of ['modelFailed', 'modelFailedShort']) {
      for (const guess of [network, MEMORY[language], AGAIN[language]]) assert.doesNotMatch(STATUS_STRINGS[language][key], guess, `${language}.${key}`)
    }
  }
})

test('the window says it by the reason everywhere it says it', () => {
  const app = source('App.jsx')
  assert.equal(app.match(/T\(modelFailedKey\(asrReason\)\)/g)?.length, 1)  // the notice with the button
  assert.equal(app.match(/'modelFailedShort'/g)?.length, 2)                // the pill and the toast
  assert.doesNotMatch(app, /'modelFailed'/)
  // Both ways the reason arrives: the two-second look and the state events.
  assert.match(app, /setAsrReason\(m\.asr_error_reason \|\| ''\)/)
  assert.match(app, /if \('asr_error' in ev\) \{[^}]*setAsrReason\(ev\.asr_error_reason \|\| ''\)/)
  const setup = source('components/DesktopOnboarding.jsx')
  assert.match(setup, /models\?\.asr_error \? T\(modelFailedKey\(models\.asr_error_reason\)\)/)
  // The old sentence, which always blamed the network, is gone.
  assert.doesNotMatch(source('i18n.js'), /^\s*modelFailed:/m)
})

test('setup does not tick the model step for a model that would not load', () => {
  // Its files are all there, so "ready" alone would tick the step and hide the words and the button.
  const line = source('components/DesktopOnboarding.jsx').match(/const modelOk = (.*)/)[1]
  const ok = (models) => new Function('models', 'readyValues', `return ${line}`)(models, Object.values(models.ready))
  assert.equal(ok({ ready: { whisper: true }, pipeline_ready: false, asr_error: 'asr_unavailable' }), false)
  assert.equal(ok({ ready: { whisper: true }, pipeline_ready: false, asr_error: '' }), false)  // still loading
  assert.equal(ok({ ready: { whisper: true }, pipeline_ready: true, asr_error: '' }), true)
  assert.equal(ok({ ready: { whisper: true, voice: false }, pipeline_ready: true, asr_error: '' }), false)
  assert.equal(ok({ ready: {}, pipeline_ready: true, asr_error: '' }), false)
})
