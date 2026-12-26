// Pairing, the confirmation of a plugin's start and disconnecting, clicked in a
// headless browser against the real service; the plugin is this script, using
// Node's own fetch. Not part of CI (it needs a browser). From the root:
//
//   npm --prefix ui ci && npm --prefix ui run build
//   node tests/ui_e2e/connector_e2e.mjs <screenshot-directory>
import { spawn } from 'node:child_process'
import { createHash, createHmac, randomBytes } from 'node:crypto'
import { createRequire } from 'node:module'
import { chmodSync, mkdirSync, mkdtempSync, readdirSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import assert from 'node:assert/strict'
import { authorised, launchCodes, openWindow } from './access.mjs'

const root = resolve(import.meta.dirname, '../..')
const { chromium } = createRequire(join(root, 'ui/package.json'))('playwright')
const out = resolve(process.argv[2] || join(tmpdir(), 'deban-connector-screenshots'))
mkdirSync(out, { recursive: true })
const python = process.env.PYTHON || join(root, '.venv/bin/python')
const PORT = Number(process.env.E2E_PORT || 28771)
const DOOR = Number(process.env.E2E_CONNECTOR_PORT || 28772)
const BASE = `http://127.0.0.1:${PORT}`
const dir = mkdtempSync(join(tmpdir(), 'deban-e2e-'))
const pairs = join(dir, 'pair')
mkdirSync(pairs, { mode: 0o700 })

const hm = (secret, ...parts) => createHmac('sha256', secret).update(parts.join('\n')).digest('hex')
const sha = (data) => createHash('sha256').update(data).digest('hex')
const door = async (path, { method = 'GET', body, headers } = {}) => {
  const r = await fetch(`http://127.0.0.1:${DOOR}${path}`, { method, body, headers })
  return { status: r.status, headers: r.headers, text: await r.text() }
}
let key, connection
const ask = async (method, path, body) => {
  const data = body === undefined ? '' : JSON.stringify(body)
  const when = String(Math.floor(Date.now() / 1000))
  const nonce = randomBytes(16).toString('hex')
  const r = await door(path, { method, body: method === 'POST' ? data : undefined, headers: {
    'X-Deban-Conn': connection, 'X-Deban-Time': when, 'X-Deban-Nonce': nonce,
    'X-Deban-Sign': hm(key, 'deban1', method, path, when, nonce, sha(data)) } })
  if (r.status < 400) assert.equal(r.headers.get('x-deban-sign'), hm(key, 'deban1-response', nonce, String(r.status), sha(r.text)))
  return { status: r.status, body: JSON.parse(r.text) }
}
const shut = () => door('/v1/hello').then(() => false, () => true)
const until = async (what, check) => {
  for (let i = 0; i < 100; i++) { if (await check()) return; await new Promise((r) => setTimeout(r, 100)) }
  throw new Error(`never: ${what}`)
}

const codes = launchCodes()
const server = spawn(python, [join(root, 'tests/ui_e2e/connector_server.py')], {
  env: { ...process.env, MC_DATA_DIR: join(dir, 'data'), HOME: dir, XDG_DATA_HOME: join(dir, 'xdg'), MC_PORT: String(PORT),
         HF_HUB_OFFLINE: '1', E2E_PAIR_DIR: pairs, E2E_CONNECTOR_PORT: String(DOOR), ...codes },
  stdio: ['pipe', 'ignore', 'inherit'],
})
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined })
try {
  await until('the service', async () => (await fetch(`${BASE}/health`).then((r) => r.ok, () => false)))
  const call = await authorised(BASE, codes.E2E_CODE_SCRIPT)
  const context = await browser.newContext({ viewport: { width: 1100, height: 760 }, locale: 'zh-CN' })
  const page = await context.newPage()
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await openWindow(page, BASE, codes.E2E_CODE_BROWSER)
  const dialog = (kind) => page.locator(`[data-consent="${kind}"]`)
  const ready = (kind) => page.locator(`[data-consent="${kind}"][data-armed="true"]`)
  const settled = () => new Promise((r) => setTimeout(r, 300))
  const pause = (ms) => new Promise((r) => setTimeout(r, ms))
  const quiet = () => pause(1300)   // the pause after a "no"
  const stopped = async () => (await (await call('/api/connector/state')).json()).stopped
  const askAgain = () => call('/api/connector/ask-again', { method: 'POST' })
  const onTop = (locator) => locator.evaluate((el) => {
    const box = el.getBoundingClientRect()
    return el.contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2))
  })
  const oneTimeFile = () => {
    const secret = randomBytes(32)
    const name = randomBytes(16).toString('hex')
    writeFileSync(join(pairs, name), secret.toString('hex'), { mode: 0o600, flag: 'wx' })
    chmodSync(join(pairs, name), 0o600)
    return { secret, name }
  }
  const sayHello = async () => {
    const { secret, name } = oneTimeFile()
    const nonce = randomBytes(16).toString('hex')
    const r = await door('/v1/pair', { method: 'POST', body: JSON.stringify({ nonce, file: name }) })
    const hello = JSON.parse(r.text)
    const proof = (label) => hm(secret, label, hello.pair_id, nonce, hello.server_nonce)
    return { status: r.status, hello, proof, name }
  }
  const begin = async () => {
    const h = await sayHello()
    assert.equal(h.status, 200)
    assert.equal(h.hello.proof, h.proof('deban-pair-server'))
    await door('/v1/pair/confirm', { method: 'POST', body: JSON.stringify({ pair_id: h.hello.pair_id, proof: h.proof('deban-pair-client') }) })
    await dialog('connector-pair').waitFor()
    return h
  }
  const askStart = async () => (await ask('POST', '/v1/meeting/start', {})).body
  const statusOf = async (request) => (await ask('GET', `/v1/request/${request}`)).body.status

  // Nobody connected: the port is shut and nothing about it shows.
  await page.locator('.onboard').waitFor()
  assert.equal(await shut(), true)
  assert.equal(await page.locator('[data-consent]').count(), 0)
  server.stdin.write('orca\n')          // said by anything: no one-time file, so nothing opens
  await pause(500)
  assert.equal(await shut(), true)

  // The plugin starts Deban again: the question shows over the first-run page.
  const { name } = oneTimeFile()
  server.stdin.write('orca\n')
  await until('the port', async () => !(await shut()))
  rmSync(join(pairs, name))
  const first = await begin()
  assert.deepEqual(readdirSync(pairs), [])
  const shown = await page.locator('.connector-code').textContent()
  assert.equal(shown, String(parseInt(first.proof('deban-pair-code').slice(0, 8), 16) % 10000).padStart(4, '0'))
  // A click or a key meant for something else, as it appears, does nothing.
  assert.equal(await dialog('connector-pair').getAttribute('data-armed'), 'false')
  await dialog('connector-pair').locator('.answer-yes').click({ force: true })
  await page.keyboard.press('Enter')
  await page.keyboard.press('Escape')
  await page.mouse.click(5, 5)
  assert.equal(await dialog('connector-pair').count(), 1)
  assert.equal(await page.locator('.iv-backdrop').count(), 0)
  await ready('connector-pair').waitFor()
  await until('focus on no', async () => (await page.evaluate(() => document.activeElement.textContent)) === '不允许')
  await settled()
  await page.screenshot({ path: join(out, 'pair.png') })
  await page.keyboard.press('Enter')   // the safe button has the focus
  await until('denied', async () => (await dialog('connector-pair').count()) === 0)
  assert.equal(await stopped(), true)
  await quiet()
  assert.equal((await sayHello()).hello.error, 'turned_off')
  assert.equal(await page.locator('[data-consent]').count(), 0)
  await askAgain()

  // A one-time file named twice: said on a card that does not vouch for the asker either.
  const first_ = await sayHello()
  const again = await door('/v1/pair', { method: 'POST', body: JSON.stringify({ nonce: randomBytes(16).toString('hex'), file: first_.name }) })
  assert.equal(JSON.parse(again.text).error, 'taken')
  await ready('taken').waitFor()
  assert.equal(await dialog('taken').locator('.connector-from').textContent(), '连接请求')
  await settled()
  await page.screenshot({ path: join(out, 'taken.png') })
  await dialog('taken').locator('.answer-yes').click()
  await quiet()

  const second = await begin()
  assert.equal(await dialog('connector-pair').locator('.connector-from').textContent(), '连接请求')
  await ready('connector-pair').locator('.answer-yes').click()
  connection = second.hello.pair_id
  key = Buffer.from(second.proof('deban-connector-key'), 'hex')
  await until('connected', async () => (await ask('GET', '/v1/status')).status === 200)

  // A start: first the voiceprint question of a first meeting, then consent.
  const asked = await askStart()
  await ready('voiceprint').locator('button.primary').click()
  await ready('connector-start').waitFor()
  assert.equal((await ask('GET', '/v1/status')).body.meeting, null)
  await settled()
  await page.screenshot({ path: join(out, 'start.png') })
  await dialog('connector-start').locator('.answer-yes').click()
  await until('started', async () => (await statusOf(asked.request)) === 'started')
  const meeting = (await ask('GET', '/v1/status')).body.meeting
  assert.ok(meeting)
  await ask('POST', `/v1/meeting/${meeting}/end`, {})
  await until('final', async () => (await ask('GET', `/v1/meeting/${meeting}`)).body.state === 'final')

  // "Don't allow", Escape and closing the window mean no; two in a row stop the questions.
  for (const refuse of [
    () => dialog('connector-start').locator('button.primary').click(),
    async () => { await dialog('connector-start').locator('button.primary').focus(); await page.keyboard.press('Escape') },
    () => page.evaluate(() => window.dispatchEvent(new Event('deban-window-closed'))),
  ]) {
    await askAgain()
    const { request } = await askStart()
    await ready('connector-start').waitFor()
    await refuse()
    await until('refused', async () => (await statusOf(request)) === 'denied')
    await until('gone', async () => (await page.locator('[data-consent]').count()) === 0)
  }
  await askAgain()
  for (let i = 0; i < 2; i++) {
    await quiet()
    await askStart()
    await ready('connector-start').locator('button.primary').click()
    await until('gone', async () => (await page.locator('[data-consent]').count()) === 0)
  }
  await quiet()
  assert.equal((await askStart()).error, 'turned_off')
  await askAgain()

  // Settings stay reachable with a question up, and a dialog of Deban's own lies over it.
  await call('/api/desktop/onboarding', { method: 'POST' })
  await page.reload()
  const waiting = await askStart()
  await ready('connector-start').waitFor()
  await page.locator('.nav-foot button.navlink').click()
  const card = page.locator('[data-setting="connected-apps"]')
  await card.waitFor()
  await settled()
  await page.screenshot({ path: join(out, 'connected-apps.png') })
  await card.locator('button', { hasText: '撤销连接' }).click()
  await page.locator('.modal .m-btns').waitFor()
  assert.equal(await onTop(dialog('connector-start').locator('.answer-yes')), false)
  await page.locator('.modal .m-btns button').first().click()
  await until('their dialog gone', async () => (await page.locator('.modal .m-btns').count()) === 0)
  assert.equal(await onTop(dialog('connector-start').locator('.answer-yes')), false)   // Settings is one too
  await page.locator('.settings-dialog .drawer-x').click()
  assert.equal(await onTop(dialog('connector-start').locator('.answer-yes')), true)
  assert.equal(await statusOf(waiting.request), 'waiting')

  // The third button: not this one, and disconnect.
  await ready('connector-start').locator('.answer-stop').click()
  await until('shut', shut)
  await page.locator('.nav-foot button.navlink').click()
  await until('stopped shown', async () => (await card.locator('button', { hasText: '重新允许询问' }).count()) === 1)
  assert.equal(await page.locator('[data-consent]').count(), 0)
  await settled()
  await page.screenshot({ path: join(out, 'stopped.png') })
  await card.locator('button', { hasText: '重新允许询问' }).click()
  await until('no card', async () => (await card.count()) === 0)
  await page.locator('.settings-dialog .drawer-x').click()

  // Connected once more: in a meeting the plugin started, the window's own microphone
  // switch works, and a pause made with the window's address stays the window's.
  oneTimeFile()
  server.stdin.write('orca\n')
  await until('the port', async () => !(await shut()))
  rmSync(pairs, { recursive: true }); mkdirSync(pairs, { mode: 0o700 })
  const third = await begin()
  await ready('connector-pair').locator('.answer-yes').click()
  connection = third.hello.pair_id
  key = Buffer.from(third.proof('deban-connector-key'), 'hex')
  await until('connected', async () => (await ask('GET', '/v1/status')).status === 200)
  const live = await askStart()
  await ready('connector-start').locator('.answer-yes').click()
  await until('started', async () => (await statusOf(live.request)) === 'started')
  const mic = async () => (await (await call('/api/status')).json()).mic
  assert.equal(await mic(), true)
  await page.locator('.mic-toggle').click()
  await until('mic off', async () => (await mic()) === false)
  const running = (await ask('GET', '/v1/status')).body.meeting
  // Paused by the plugin, the window says by whom; paused at the window's address, it is just paused.
  const pill = (text) => page.getByText(text, { exact: true }).waitFor()
  await ask('POST', `/v1/meeting/${running}/pause`, {})
  await pill('已暂停（由 Orca 插件）')
  await ask('POST', `/v1/meeting/${running}/resume`, {})
  await call('/api/meeting/pause', { method: 'POST' })
  await pill('已暂停')
  assert.equal((await ask('POST', `/v1/meeting/${running}/resume`, {})).body.error, 'paused_in_deban')
  await call('/api/meeting/resume', { method: 'POST' })
  await ask('POST', `/v1/meeting/${running}/end`, {})
  await call('/api/connector/disconnect', { method: 'POST' })
  await until('shut', shut)
  assert.equal((await (await call('/api/meeting/start', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })).json()).error, 'consent_required')
  assert.deepEqual(errors, [])
  console.log('connector e2e passed')
} finally {
  await browser.close()
  if (server.exitCode === null) {
    const gone = new Promise((r) => server.once('exit', r))
    server.kill()
    await gone
  }
  rmSync(dir, { recursive: true, force: true })
}
