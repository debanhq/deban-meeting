import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import {
  CAPTION_WAIT_SEC, captionCheck, captionHint, isLocalAddress, micMessage, needsProxyNote, recordingOffKey, stanceGivenUp, summaryReasonKey,
} from '../ui/src/liveStatus.js'
import { STATUS_STRINGS } from '../ui/src/statusStrings.js'

const at = (elapsed, captions, sysHeard) => captionHint({ elapsed, captions, sysHeard })

test('no hint before 30 seconds, and none once there is a caption', () => {
  assert.equal(CAPTION_WAIT_SEC, 30)
  assert.equal(at(29.9, 0, false), null)
  assert.equal(at(30, 0, false), 'B')
  assert.equal(at(300, 1, false), null)
  assert.equal(at(NaN, 0, false), null)
})

test('silent all the way: nothing from the computer', () => {
  for (const elapsed of [30, 60, 600]) assert.equal(at(elapsed, 0, false), 'B')
})

test('somebody speaks after 30 seconds: the hint shows and then goes', () => {
  assert.equal(at(31, 0, false), 'B')
  assert.equal(at(33, 0, true), 'C')
  assert.equal(at(35, 1, true), null)
})

test('only the microphone has sound: still nothing from the computer', () => {
  // The server counts only the computer's channel (tests/test_sound_heard.py).
  assert.equal(at(45, 0, false), 'B')
  // What the user says becomes a caption, and the hint goes.
  assert.equal(at(46, 1, false), null)
})

test('only the other side has sound and none of it is recognised yet', () => {
  assert.equal(at(45, 0, true), 'C')
})

test('a pause holds the recorded time, so the hint does not appear during it', () => {
  // Live.jsx stops advancing the elapsed time while paused.
  assert.equal(at(20, 0, false), null)
  assert.equal(at(20, 0, false), null)
})

test('A when the sound cannot be told', () => {
  assert.equal(at(40, 0, null), 'A')
  assert.equal(at(40, 0, undefined), 'A')
})

test('what to check follows A and B only, by operating system', () => {
  assert.equal(captionCheck('A', 'windows'), 'captionCheckWindows')
  assert.equal(captionCheck('B', 'mac'), 'captionCheckMac')
  assert.equal(captionCheck('C', 'mac'), null)
  assert.equal(captionCheck('B', 'browser'), null)
  assert.equal(captionCheck(null, 'mac'), null)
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

test('one notice for one missing sound: the capture\'s, which knows why', () => {
  for (const sysHeard of [false, null, undefined]) {
    assert.equal(captionHint({ elapsed: 60, captions: 0, sysHeard, computerSaid: true }), null)
  }
  assert.equal(captionHint({ elapsed: 60, captions: 0, sysHeard: true, computerSaid: true }), 'C')  // another matter
  assert.equal(captionHint({ elapsed: 60, captions: 0, sysHeard: false, computerSaid: false }), 'B')
  assert.equal(micMessage('unavailable', 'mac', true), null)
  assert.equal(micMessage('unavailable', 'mac', false), 'micMac')
  const app = readFileSync(new URL('../ui/src/App.jsx', import.meta.url), 'utf8')
  assert.ok(app.includes('computerSaid={!!sound.computer} micSaid={!!sound.microphone}'))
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
