// Run with `node --test tests/ui_connector.test.mjs` (also run by test_ui_connector.py).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { answerAway, answerPair, answerStart, answerStill, leftBehind } from '../ui/src/connectorFlow.js'
import { CONNECTOR_STRINGS } from '../ui/src/connectorStrings.js'

const AI = { name: 'OpenAI', provider: 'openai', base_url: 'https://api.openai.com/v1' }

function io(state, answers) {
  const log = []
  return {
    log,
    api: async () => state,
    post: async (path, body) => { log.push(['post', path, body]); return {} },
    ask: async (kind) => { log.push(['ask', kind]); return answers[kind] ?? null },
  }
}
const posts = (x) => x.log.filter((l) => l[0] === 'post').map((l) => l[1])
const asked = (x) => x.log.filter((l) => l[0] === 'ask').map((l) => l[1])
const settled = { recording_notice: false, voiceprint: 'declined', ai: null }

test('the recording question is asked even with the reminder off, and only its yes confirms', async () => {
  const yes = io(settled, { 'connector-start': { ok: true } })
  await answerStart(yes, 'r1')
  assert.deepEqual(asked(yes), ['connector-start'])
  assert.deepEqual(posts(yes), ['/connector/start/r1/confirm'])
})

for (const [name, answer] of [['no', { ok: false }], ['dismissed', null], ['anything else', { ok: 'yes' }]]) {
  test(`a start answered with ${name} is cancelled`, async () => {
    const x = io(settled, { 'connector-start': answer })
    await answerStart(x, 'r1')
    assert.deepEqual(posts(x), ['/connector/start/r1/cancel'])
  })
}

test('a first meeting asks the other questions first, and dismissing any one cancels', async () => {
  const fresh = { recording_notice: true, voiceprint: 'undecided', ai: AI }
  const all = io(fresh, { ai: { ok: true }, voiceprint: { ok: false }, 'connector-start': { ok: true } })
  await answerStart(all, 'r2')
  assert.deepEqual(asked(all), ['ai', 'voiceprint', 'connector-start'])
  assert.equal(posts(all).at(-1), '/connector/start/r2/confirm')
  for (const answers of [{}, { ai: { ok: false } }]) {
    const x = io(fresh, answers)
    await answerStart(x, 'r2')
    assert.ok(!posts(x).includes('/connector/start/r2/confirm'))
    assert.equal(posts(x).at(-1), '/connector/start/r2/cancel')
  }
})

test('a yes waits for the system questions before the meeting is confirmed', async () => {
  const x = io(settled, { 'connector-start': { ok: true } })
  const order = []
  const post = x.post
  x.post = async (path, body) => { order.push(path); return post(path, body) }
  x.prepare = async (id) => { await new Promise((r) => setTimeout(r, 30)); order.push(`prepared ${id}`) }
  await answerStart(x, 'r5')
  assert.deepEqual(order, ['prepared r5', '/connector/start/r5/confirm'])
})

test('the third button disconnects, and confirms nothing', async () => {
  const x = io(settled, { 'connector-start': { ok: false, disconnect: true } })
  await answerStart(x, 'r4')
  assert.deepEqual(posts(x), ['/connector/disconnect'])
})

test('without the consent state nothing is confirmed', async () => {
  const x = io(null, { 'connector-start': { ok: true } })
  await answerStart(x, 'r3')
  assert.deepEqual(asked(x), [])
  assert.deepEqual(posts(x), ['/connector/start/r3/cancel'])
})

test('pairing is allowed by its button only', async () => {
  for (const [answer, path] of [[{ ok: true }, 'approve'], [{ ok: false }, 'deny'], [null, 'deny']]) {
    const x = io(settled, { 'connector-pair': answer })
    await answerPair(x, { id: 'p', code: '0042' })
    assert.deepEqual(posts(x), [`/connector/pair/p/${path}`])
  }
})

test('the four languages have the same words', () => {
  const keys = Object.keys(CONNECTOR_STRINGS.en).sort()
  for (const language of ['zh', 'ja', 'zh-Hant']) assert.deepEqual(Object.keys(CONNECTOR_STRINGS[language]).sort(), keys, language)
})

test('every word the dialogs and the list use exists', () => {
  for (const file of ['ConnectorHost.jsx', 'ConnectedApps.jsx']) {
    const source = readFileSync(new URL(`../ui/src/components/${file}`, import.meta.url), 'utf8')
    for (const [, key] of source.matchAll(/CT\('(\w+)'/g)) assert.ok(CONNECTOR_STRINGS.en[key], `${file}: ${key}`)
  }
})

// What the card must be, read from its source; the clicks are in ui_e2e.
test('the card has no backdrop, waits before its buttons work, and puts "don\'t allow" first', () => {
  const source = readFileSync(new URL('../ui/src/components/ConnectorHost.jsx', import.meta.url), 'utf8')
  assert.ok(!source.includes('-backdrop'))
  assert.match(source, /const ARM_MS = 1000/)
  assert.equal(source.match(/<button /g).length, source.match(/disabled=\{!armed\}/g).length)
  assert.ok(source.indexOf('ref={safe}') < source.indexOf('answer-yes'))
})

// Nobody may be there: only a button answers either of these.
for (const [name, flow, kind, seen] of [
  ['still there', answerStill, 'connector-still', '/connector/still-there'],
  ['the plugin has gone', answerAway, 'connector-away', '/connector/away-seen'],
]) {
  test(`${name}: its two buttons, and a dismissal answers nothing`, async () => {
    const stop = io(settled, { [kind]: { ok: true } })
    await flow(stop, { id: 'q' })
    assert.deepEqual(posts(stop), ['/connector/end'])
    const go = io(settled, { [kind]: { ok: false } })
    await flow(go, { id: 'q' })
    assert.deepEqual(posts(go), [seen])
    const nothing = io(settled, {})
    await flow(nothing, { id: 'q' })
    assert.deepEqual(posts(nothing), [])
  })
}

test('the pairing card says that a yes there lets the plugin start recording by itself', () => {
  const asksEachTime = { zh: '每次都要您确认', 'zh-Hant': '每次都要您確認', ja: 'その都度', en: 'each time' }
  const said = { zh: ['直接开始录音', '菜单栏', '断开'], 'zh-Hant': ['直接開始錄音', '選單列', '中斷'],
    ja: ['録音を開始', 'メニューバー', '切断'], en: ['starts recording', 'menu bar', 'disconnect'] }
  for (const [language, phrase] of Object.entries(asksEachTime)) {
    const words = CONNECTOR_STRINGS[language].conPairAllows
    assert.ok(!words.includes(phrase), `${language} still says it asks each time: ${words}`)
    for (const part of said[language]) assert.ok(words.includes(part), `${language}: ${part}`)
  }
})

test('a card that would replace the connection there is says so', () => {
  const host = readFileSync(new URL('../ui/src/components/ConnectorHost.jsx', import.meta.url), 'utf8')
  // Refused, nothing is turned off: the sentence that says it will not be asked again is left out.
  assert.match(host, /data\.replaces \? \[CT\('conPairReplaces'\), allows\] : \[allows, CT\('conPairWarn'\)\]/)
  for (const language of ['zh', 'zh-Hant', 'ja', 'en']) assert.ok(CONNECTOR_STRINGS[language].conPairReplaces, language)
})

test('with the recording off, a card about a meeting left behind does not say it is recording', () => {
  const on = { still: ['conStillTitle', 'conStillBody'], away: ['conAwayTitle', 'conAwayBody'] }
  for (const [name, [title, body]] of Object.entries(on)) {
    assert.deepEqual(leftBehind(`connector-${name}`, { off: false }), { title, body })
    assert.deepEqual(leftBehind(`connector-${name}`, { off: true }), { title: `${title}Off`, body: `${body}Off` })
  }
  // Paused, it already says nothing is being recorded.
  assert.deepEqual(leftBehind('connector-away', { paused: true, off: true }), { title: 'conAwayPausedTitle', body: 'conAwayPausedBody' })
  const recording = { zh: ['还在录音', '录到的'], 'zh-Hant': ['還在錄音', '錄到的'], ja: ['録音中', '録音した'], en: ['Still recording', 'recorded'] }
  for (const [language, words] of Object.entries(recording)) {
    const strings = CONNECTOR_STRINGS[language]
    for (const text of [strings.conStillTitleOff, strings.conStillBodyOff(10), strings.conAwayTitleOff, strings.conAwayBodyOff]) {
      for (const word of words) assert.ok(!text.includes(word), `${language}: ${text}`)
    }
  }
})

test('the question and the notice say that what was recorded is kept', () => {
  const kept = {
    zh: ['停之前录到的都会保存', '停之前录到的都会保存', '之前录到的都会保存'],
    'zh-Hant': ['停止前錄到的都會儲存', '停止前錄到的都會儲存', '之前錄到的都會儲存'],
    ja: ['録音した内容はすべて保存されます', '録音した内容はすべて保存されます', '録音した内容はすべて保存されます'],
    en: ['Everything recorded up to then is kept', 'Everything recorded until you end it is kept', 'Everything recorded so far is kept'],
  }
  for (const [language, words] of Object.entries(kept)) {
    const strings = CONNECTOR_STRINGS[language]
    for (const [i, text] of [strings.conStillBody(10), strings.conAwayBody, strings.conAwayPausedBody].entries()) {
      assert.ok(text.includes(words[i]), `${language}: ${text}`)
    }
    assert.ok(strings.conStillBody(10).includes('10'), language)
    assert.match(strings.conModelWait, /486 MB.*huggingface\.co/, language)
  }
  assert.match(CONNECTOR_STRINGS.en.conStillBody(1), /another 1 minute,/)
  // It ends only when nobody answers and the computer is left alone: both are said.
  const untouched = { zh: '没人碰', 'zh-Hant': '沒人碰', ja: '操作もない', en: 'untouched' }
  for (const [language, words] of Object.entries(untouched)) {
    assert.ok(CONNECTOR_STRINGS[language].conStillBody(10).includes(words), language)
    // The app's name is never written out: every build says its own.
    for (const [key, value] of Object.entries(CONNECTOR_STRINGS[language])) {
      assert.ok(!String(value).includes('Deban Meeting'), `${language}.${key}`)
    }
  }
})

test('a card about a meeting left behind has its page, with the End button, behind it', () => {
  const host = readFileSync(new URL('../ui/src/components/ConnectorHost.jsx', import.meta.url), 'utf8')
  assert.match(host, /state\.away\?\.id \|\| current === state\.still\?\.id\) window\.dispatchEvent\(new Event\('deban-meeting-behind'\)\)/)
  assert.match(readFileSync(new URL('../ui/src/views/Live.jsx', import.meta.url), 'utf8'), /className="end-btn" onClick=\{ctl\.end\}/)
  assert.ok(host.includes("if (await ask(state.notice)) void post('/connector/notice-seen'"))
})

test('putting the page behind a card takes nothing away', () => {
  // A checkout on Windows ends its lines with CR LF.
  const app = readFileSync(new URL('../ui/src/App.jsx', import.meta.url), 'utf8').replace(/\r\n/g, '\n')
  const handler = app.match(/const behind = (\(\) => \{.*\})\n\s+window\.addEventListener\('deban-meeting-behind', behind\)/)[1]
  const run = (tag) => {
    const done = []
    const fn = new Function('document', 'setView', 'setSettingsOpen', `return ${handler}`)(
      { activeElement: tag && { tagName: tag } }, (v) => done.push(['view', v]), (v) => done.push(['settings', v]))
    fn()
    return done
  }
  assert.deepEqual(run('BODY'), [['view', 'live']])
  assert.deepEqual(run(null), [['view', 'live']])
  for (const tag of ['INPUT', 'TEXTAREA', 'SELECT']) assert.deepEqual(run(tag), [], tag)
})

test('the card about a meeting ended for want of an answer says what was kept when its recording had stopped', () => {
  assert.deepEqual(leftBehind('unattended_ended', { off: false }), { title: 'conEndedTitle', body: 'conEndedBody' })
  assert.deepEqual(leftBehind('unattended_ended', { off: true }), { title: 'conEndedTitle', body: 'conEndedBodyOff' })
  const recorded = { zh: '录到的', 'zh-Hant': '錄到的', ja: '録音した', en: 'recorded' }
  for (const [language, word] of Object.entries(recorded)) {
    const said = CONNECTOR_STRINGS[language].conEndedBodyOff
    assert.ok(said && !said.includes(word), `${language}: ${said}`)
  }
})
