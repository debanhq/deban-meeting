// Pairing, the confirmation of a plugin's start and revoking, clicked in a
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
  stdio: ['ignore', 'ignore', 'inherit'],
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
  const settled = () => new Promise((r) => setTimeout(r, 600))   // past the fade-in, for the pictures

  // Nobody connected: the port is shut and nothing about it shows.
  await page.locator('.onboard').waitFor()
  assert.equal(await shut(), true)
  assert.equal(await page.locator('[data-consent]').count(), 0)

  // The app is started for the plugin; the question shows over the first-run page.
  server.kill('SIGUSR1')
  await until('the port', async () => !(await shut()))
  const secret = randomBytes(32)
  const name = randomBytes(16).toString('hex')
  writeFileSync(join(pairs, name), secret.toString('hex'), { mode: 0o600, flag: 'wx' })
  chmodSync(join(pairs, name), 0o600)
  const nonce = randomBytes(16).toString('hex')
  const hello = JSON.parse((await door('/v1/pair', { method: 'POST', body: JSON.stringify({ nonce, file: name }) })).text)
  assert.equal(hello.proof, hm(secret, 'deban-pair-server', hello.pair_id, nonce, hello.server_nonce))
  assert.deepEqual(readdirSync(pairs), [])
  const proof = (label) => hm(secret, label, hello.pair_id, nonce, hello.server_nonce)
  await door('/v1/pair/confirm', { method: 'POST', body: JSON.stringify({ pair_id: hello.pair_id, proof: proof('deban-pair-client') }) })
  await dialog('connector-pair').waitFor()
  const shown = await page.locator('.connector-code').textContent()
  assert.equal(shown, String(parseInt(proof('deban-pair-code').slice(0, 8), 16) % 10000).padStart(4, '0'))
  assert.equal(await page.evaluate(() => document.activeElement.textContent), '不允许')
  await settled()
  await page.screenshot({ path: join(out, 'pair.png') })
  await page.keyboard.press('Enter')   // the safe button has the focus
  await until('denied', async () => (await dialog('connector-pair').count()) === 0)
  connection = hello.pair_id
  key = Buffer.from(proof('deban-connector-key'), 'hex')
  assert.equal((await ask('GET', '/v1/status')).status, 401)

  // Again, after the pause that follows a refusal, this time allowed.
  await new Promise((r) => setTimeout(r, 2500))
  const second = randomBytes(32), file = randomBytes(16).toString('hex'), n2 = randomBytes(16).toString('hex')
  writeFileSync(join(pairs, file), second.toString('hex'), { mode: 0o600, flag: 'wx' })
  const h2 = JSON.parse((await door('/v1/pair', { method: 'POST', body: JSON.stringify({ nonce: n2, file }) })).text)
  const p2 = (label) => hm(second, label, h2.pair_id, n2, h2.server_nonce)
  await door('/v1/pair/confirm', { method: 'POST', body: JSON.stringify({ pair_id: h2.pair_id, proof: p2('deban-pair-client') }) })
  await dialog('connector-pair').locator('button.primary').click()
  connection = h2.pair_id
  key = Buffer.from(p2('deban-connector-key'), 'hex')
  await until('connected', async () => (await ask('GET', '/v1/status')).status === 200)

  // A start: first the voiceprint question of a first meeting, then consent.
  const asked = (await ask('POST', '/v1/meeting/start', {})).body
  await dialog('voiceprint').waitFor()
  await dialog('voiceprint').locator('button.ghost').click()
  await dialog('connector-start').waitFor()
  assert.equal((await ask('GET', '/v1/status')).body.meeting, null)
  await settled()
  await page.screenshot({ path: join(out, 'start.png') })
  await dialog('connector-start').locator('button.primary').click()
  await until('started', async () => (await ask('GET', `/v1/request/${asked.request}`)).body.status === 'started')
  const meeting = (await ask('GET', '/v1/status')).body.meeting
  assert.ok(meeting)
  await ask('POST', `/v1/meeting/${meeting}/end`, {})
  await until('final', async () => (await ask('GET', `/v1/meeting/${meeting}`)).body.state === 'final')

  // Cancel, Escape, the backdrop and closing the window all mean no.
  for (const refuse of [
    () => dialog('connector-start').locator('button.ghost').click(),
    () => page.keyboard.press('Escape'),
    () => page.mouse.click(5, 5),
    () => page.evaluate(() => window.dispatchEvent(new Event('deban-window-closed'))),
  ]) {
    const request = (await ask('POST', '/v1/meeting/start', {})).body.request
    await dialog('connector-start').waitFor()
    await refuse()
    await until('refused', async () => (await ask('GET', `/v1/request/${request}`)).body.status === 'denied')
    assert.equal(await page.locator('[data-consent]').count(), 0)
  }
  // Withdrawn by the plugin: the question goes away by itself.
  const withdrawn = (await ask('POST', '/v1/meeting/start', {})).body.request
  await dialog('connector-start').waitFor()
  await ask('POST', `/v1/request/${withdrawn}/cancel`, {})
  await until('gone', async () => (await page.locator('[data-consent]').count()) === 0)

  // Settings lists it, and revoking shuts the port.
  await call('/api/desktop/onboarding', { method: 'POST' })
  await page.reload()

  // In a meeting the plugin started, the window's own microphone switch works.
  const live = (await ask('POST', '/v1/meeting/start', {})).body.request
  await dialog('connector-start').locator('button.primary').click()
  await until('started', async () => (await ask('GET', `/v1/request/${live}`)).body.status === 'started')
  const mic = async () => (await (await call('/api/status')).json()).mic
  assert.equal(await mic(), true)
  await page.locator('.mic-toggle').click()
  await until('mic off', async () => (await mic()) === false)
  await ask('POST', `/v1/meeting/${(await ask('GET', '/v1/status')).body.meeting}/end`, {})
  await until('idle', async () => !(await ask('GET', '/v1/status')).body.busy)

  // A start asked while a pairing question is open does not take that question away.
  const third = randomBytes(32), f3 = randomBytes(16).toString('hex'), n3 = randomBytes(16).toString('hex')
  writeFileSync(join(pairs, f3), third.toString('hex'), { mode: 0o600, flag: 'wx' })
  const h3 = JSON.parse((await door('/v1/pair', { method: 'POST', body: JSON.stringify({ nonce: n3, file: f3 }) })).text)
  await door('/v1/pair/confirm', { method: 'POST', body: JSON.stringify({ pair_id: h3.pair_id, proof: hm(third, 'deban-pair-client', h3.pair_id, n3, h3.server_nonce) }) })
  await dialog('connector-pair').waitFor()
  const behind = (await ask('POST', '/v1/meeting/start', {})).body.request
  await new Promise((r) => setTimeout(r, 2500))
  assert.equal(await dialog('connector-pair').count(), 1)
  await dialog('connector-pair').locator('button.ghost').click()
  await dialog('connector-start').locator('button.ghost').click()
  await until('refused', async () => (await ask('GET', `/v1/request/${behind}`)).body.status === 'denied')

  await page.locator('.nav-foot button.navlink').click()
  await page.locator('[data-setting="connected-apps"]').waitFor()
  await settled()
  await page.screenshot({ path: join(out, 'connected-apps.png') })
  await page.locator('[data-setting="connected-apps"] button', { hasText: '撤销连接' }).click()
  await page.locator('.modal .m-btns button', { hasText: '撤销连接' }).click()
  await until('shut', shut)
  await until('no card', async () => (await page.locator('[data-setting="connected-apps"]').count()) === 0)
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
