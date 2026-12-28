import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import {
  isLocalAddress, micMessage, needsProxyNote, recordingOffKey, soundHint, stanceGivenUp, summaryReasonKey,
} from '../ui/src/liveStatus.js'
import { CAPTURE_STRINGS } from '../ui/src/captureStrings.js'
import { STATUS_STRINGS } from '../ui/src/statusStrings.js'

test('the window says the sentences the service chose that have no notice of their own', () => {
  for (const notice of ['lid_closed', 'mic_silent', 'computer_not_heard', 'not_recognised', 'no_voice']) {
    assert.equal(soundHint(notice, 'mac').text, 'hint_' + notice)
    for (const lang of ['zh', 'zh-Hant', 'ja', 'en']) assert.ok(CAPTURE_STRINGS[lang]['hint_' + notice], `${lang} ${notice}`)
  }
  // What the capture reports is shown with its buttons, not a second time.
  for (const notice of [null, undefined, 'mic_missing', 'computer_denied', 'computer_silent', 'computer_still_silent', 'something_newer'])
    assert.equal(soundHint(notice, 'mac'), null, String(notice))
})

test('only Windows has something more to check when the computer is not heard', () => {
  assert.equal(soundHint('computer_not_heard', 'windows').check, 'captionCheckWindows')
  assert.equal(soundHint('computer_not_heard', 'mac').check, null)
  assert.equal(soundHint('no_voice', 'windows').check, null)
})

test('what is said while it is reconnecting and after is written in all four languages', () => {
  for (const lang of ['zh', 'zh-Hant', 'ja', 'en'])
    for (const key of ['sound_computer_reconnecting', 'sound_computer_still_silent']) assert.ok(CAPTURE_STRINGS[lang][key], `${lang} ${key}`)
  // Not heard yet is not the same as not recorded.
  assert.ok(!CAPTURE_STRINGS.zh.hint_computer_not_heard.includes('没录到'))
})

test('the microphone notice says where to look on each system', () => {
  assert.equal(micMessage(null, 'mac'), null)
  assert.equal(micMessage('denied', 'windows'), 'micDeniedWindows')
  assert.equal(micMessage('unavailable', 'windows'), 'micUnavailableWindows')
  assert.equal(micMessage('unavailable', 'mac'), 'micMac')
  assert.equal(micMessage('unavailable', 'browser'), 'micBrowser')
})

test('a missing summary has a reason the reader can act on', () => {
  for (const [code, key] of [['timeout', 'timeout'], ['http_400', 'rejected'], ['http_429', 'limit'], ['http_401', 'key'],
    ['connection_error', 'connection'], ['no_usable_answer', 'unreadable'], ['notice_required', 'notice'],
    ['missing_connection', 'missing'], ['http_500', 'other'], ['internal', 'other']]) {
    assert.equal(summaryReasonKey(code), 'summaryReason_' + key, code)
    for (const strings of Object.values(STATUS_STRINGS)) assert.ok(strings['summaryReason_' + key], key)
  }
})

test('a reply still missing two minutes after its alert is not coming', () => {
  assert.equal(stanceGivenUp(1000, 1000 + 121), true)
  assert.equal(stanceGivenUp(1000, 1000 + 119), false)
  assert.equal(stanceGivenUp(undefined, 5000), false)  // a card of the running meeting has no time
})

test('the proxy sentence follows a failure to connect to a server elsewhere only', () => {
  assert.equal(needsProxyNote('connection_error', false), true)
  assert.equal(needsProxyNote('connection_error', true), false)
  assert.equal(needsProxyNote('timeout', false), false)
  assert.equal(isLocalAddress('compatible', 'http://127.0.0.1:11434/v1'), true)
  assert.equal(isLocalAddress('compatible', 'http://[::1]:1234/v1'), true)
  assert.equal(isLocalAddress('compatible', 'http://localhost:1234/v1'), true)
  assert.equal(isLocalAddress('compatible', 'https://example.com/v1'), false)
  assert.equal(isLocalAddress('openai', ''), false)
})

test('every notice is written out in all four languages', () => {
  assert.deepEqual(Object.keys(STATUS_STRINGS).sort(), ['en', 'ja', 'zh', 'zh-Hant'])
  const keys = Object.keys(STATUS_STRINGS.zh).sort()
  for (const [language, strings] of Object.entries(STATUS_STRINGS)) {
    assert.deepEqual(Object.keys(strings).sort(), keys, language)
    for (const key of keys)  // those with a count in them are functions of it
      assert.ok((typeof strings[key] === 'function' ? strings[key](3) : strings[key]).trim(), `${language} ${key}`)
  }
})

test('the Kimi defaults are models still offered', async () => {
  const { readFile } = await import('node:fs/promises')
  const source = await readFile(new URL('../ui/src/components/AISettings.jsx', import.meta.url), 'utf8')
  assert.match(source, /kimi: \['Kimi \(Moonshot AI\)', 'kimi-k3'\]/)
  assert.match(source, /kimi_cn: \['Kimi \(Moonshot AI China\)', 'kimi-k3'\]/)
})

test('the Windows microphone hints name all three system switches', () => {
  const switches = {
    zh: ['“麦克风访问权限”', '“允许应用访问麦克风”', '“允许桌面应用访问麦克风”'],
    'zh-Hant': ['「麥克風存取權」', '「讓應用程式存取您的麥克風」', '「讓傳統型應用程式存取您的麥克風」'],
    ja: ['「マイクへのアクセス」', '「アプリがマイクにアクセスできるようにする」', '「デスクトップ アプリがマイクにアクセスできるようにする」'],
    en: ['“Microphone access”', '“Let apps access your microphone”', '“Let desktop apps access your microphone”'],
  }
  for (const [lang, names] of Object.entries(switches))
    for (const key of ['desktopWindowsMicSettings', 'micDeniedWindows'])
      for (const name of names) assert.ok(STATUS_STRINGS[lang][key].includes(name), `${lang} ${key} ${name}`)
})

test('one notice for one missing sound, and no permission is asked for with the lid shut', () => {
  assert.equal(micMessage('unavailable', 'mac', true), null)
  assert.equal(micMessage('unavailable', 'mac', false), 'micMac')
  const app = readFileSync(new URL('../ui/src/App.jsx', import.meta.url), 'utf8')
  assert.ok(app.includes("micSaid={!!sound.microphone || soundNotice === 'lid_closed'}"))
  assert.ok(app.includes("{sound.microphone && soundNotice !== 'lid_closed' &&"))
})

test('with the recording stopped, the status over the meeting says so and does not look like recording', () => {
  assert.equal(recordingOffKey('recording', null), null)
  assert.equal(recordingOffKey('recording', { at: 1, saved: true }), 'pillRecStopped')
  assert.equal(recordingOffKey('recording', { at: null }), 'pillNotRecording')
  // Paused or over, the status already says nothing of recording.
  assert.equal(recordingOffKey('paused', { at: 1 }), null)
  assert.equal(recordingOffKey('idle', { at: 1 }), null)
  for (const [language, strings] of Object.entries(STATUS_STRINGS)) {
    for (const key of ['pillRecStopped', 'pillNotRecording']) assert.ok(strings[key], `${language} ${key}`)
  }
})
