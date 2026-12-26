// Run with `node --test tests/ui_connector.test.mjs` (also run by test_ui_connector.py).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { answerPair, answerStart } from '../ui/src/connectorFlow.js'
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
