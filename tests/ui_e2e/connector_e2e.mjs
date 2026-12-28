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
// Waits are long: on a loaded machine the service and the page are slow, and a wait that is too
// short fails a run that has nothing wrong with it.
const until = async (what, check) => {
  for (let i = 0; i < 600; i++) { if (await check()) return; await new Promise((r) => setTimeout(r, 100)) }
  throw new Error(`never: ${what}`)
}

const codes = launchCodes()
const server = spawn(python, [join(root, 'tests/ui_e2e/connector_server.py')], {
  env: { ...process.env, MC_DATA_DIR: join(dir, 'data'), HOME: dir, XDG_DATA_HOME: join(dir, 'xdg'), MC_PORT: String(PORT),
         HF_HUB_OFFLINE: '1', E2E_PAIR_DIR: pairs, E2E_CONNECTOR_PORT: String(DOOR), ...codes },
  stdio: ['pipe', 'ignore', 'inherit'],
})
let browser
try {
  browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined })  // inside: the service is ended if this fails
  await until('the service', async () => (await fetch(`${BASE}/health`).then((r) => r.ok, () => false)))
  const call = await authorised(BASE, codes.E2E_CODE_SCRIPT)
  const context = await browser.newContext({ viewport: { width: 1100, height: 760 }, locale: 'zh-CN' })
  context.setDefaultTimeout(90_000)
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
    // A button that is off is not hit itself: whether the card is what is there.
    return el.closest('.connector-card').contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2))
  })
  const oneTimeFile = () => {
    const secret = randomBytes(32)
    const name = randomBytes(16).toString('hex')
    writeFileSync(join(pairs, name), secret.toString('hex'), { mode: 0o600, flag: 'wx' })
    chmodSync(join(pairs, name), 0o600)
    return { secret, name }
  }
  const askToPair = async (secret, name) => {
    const nonce = randomBytes(16).toString('hex')
    const r = await door('/v1/pair', { method: 'POST', body: JSON.stringify({ nonce, file: name, proof: hm(secret, 'deban-pair-client', name, nonce) }) })
    const hello = JSON.parse(r.text)
    const proof = (label) => hm(secret, label, hello.pair_id, nonce, hello.server_nonce)
    return { status: r.status, hello, proof, secret, name }
  }
  const sayHello = async () => {
    const { secret, name } = oneTimeFile()
    return askToPair(secret, name)
  }
  const begin = async () => {
    const h = await sayHello()
    assert.equal(h.status, 200)
    assert.equal(h.hello.proof, h.proof('deban-pair-server'))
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
  // In a small window, as the one that comes beside the panel, the card and both buttons fit.
  for (const [width, height] of [[680, 720], [600, 600]]) {
    await page.setViewportSize({ width, height })
    await pause(300)
    await page.screenshot({ path: join(out, `pair-${width}.png`) })
    for (const button of await dialog('connector-pair').locator('button').all()) {
      const box = await button.boundingBox()
      assert.ok(box.x >= 0 && box.y >= 0 && box.x + box.width <= width && box.y + box.height <= height, `${width}: ${JSON.stringify(box)}`)
    }
    assert.ok((await page.locator('.connector-code').boundingBox()).y >= 0, `${width}: the number`)
  }
  await page.setViewportSize({ width: 1100, height: 760 })
  await ready('connector-pair').waitFor()
  await until('focus on no', async () => (await page.evaluate(() => document.activeElement.textContent)) === '不允许')
  await page.keyboard.press('Enter')   // the safe button has the focus
  await until('denied', async () => (await dialog('connector-pair').count()) === 0)
  assert.equal(await stopped(), true)
  await quiet()
  assert.equal((await sayHello()).hello.error, 'turned_off')
  assert.equal(await page.locator('[data-consent]').count(), 0)
  await askAgain()

  // A one-time file named twice: said on a card that does not vouch for the asker either.
  const first_ = await sayHello()
  assert.equal((await askToPair(first_.secret, first_.name)).hello.error, 'taken')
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

  // The app's page turns "keep sound files" on or off: the window's switch says the same at once,
  // never "not kept" over a meeting that would be.
  const followsTheApp = async (box) => {
    await box.waitFor({ state: 'attached' })
    const was = await box.isChecked()
    for (const on of [!was, was]) {
      assert.equal((await ask('POST', '/v1/setup/saves_audio', { on })).status, 200)
      await until(`the window's switch ${on}`, async () => (await box.isChecked()) === on)
    }
  }

  // Settings stay reachable with a question up and do not cover it; a dialog of Deban's own does.
  // The question comes while the page, just loaded, has asked what is waiting but is not yet
  // listening for events: the stream of them is held back until after it. It is not missed.
  await call('/api/desktop/onboarding', { method: 'POST' })
  let listen
  const held = new Promise((resolve) => { listen = resolve })
  await page.route('**/events*', async (route) => { await held; await route.continue() })
  const looked = page.waitForResponse((r) => r.url().includes('/api/connector/state'))
  await page.reload()
  await looked
  await settled()
  const waiting = await askStart()
  listen()
  await ready('connector-start').waitFor()
  await page.unroute('**/events*')
  await page.locator('.nav-foot button.navlink').click()
  const card = page.locator('[data-setting="connected-apps"]')
  await card.waitFor()
  await settled()
  await page.screenshot({ path: join(out, 'connected-apps.png') })
  await followsTheApp(page.locator('.settings-dialog [data-setting="record-audio"] input'))
  await card.locator('button', { hasText: '撤销连接' }).click()
  await page.locator('.modal .m-btns').waitFor()
  assert.equal(await onTop(dialog('connector-start').locator('.answer-yes')), false)
  await page.locator('.modal .m-btns button').first().click()
  await until('their dialog gone', async () => (await page.locator('.modal .m-btns').count()) === 0)
  assert.equal(await onTop(dialog('connector-start').locator('.answer-yes')), true)   // Settings is not
  await ready('connector-start').waitFor()                                             // and it can be answered there
  await settled()
  await page.screenshot({ path: join(out, 'card-over-settings.png') })
  await page.locator('.settings-dialog .drawer-x').click()
  assert.equal(await onTop(dialog('connector-start').locator('.answer-yes')), true)
  await page.locator('.opt[data-option="sound"]').click()
  await followsTheApp(page.locator('.meeting-record-row input[type=checkbox]'))   // on the start page behind the card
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
  // The microphone was turned off above, so nothing is said of one staying connected.
  assert.equal((await page.locator('[data-notice="paused"]').innerText()).trim(), '已暂停，不会记录。')
  assert.equal((await ask('POST', `/v1/meeting/${running}/resume`, {})).body.error, 'paused_in_deban')
  await call('/api/meeting/resume', { method: 'POST' })
  await page.locator('[data-notice="paused"]').waitFor({ state: 'detached' })
  // The record shows both pauses, each from when to when.
  await until('pause lines', async () => (await page.locator('[data-pause]').allInnerTexts()).filter((t) => /^暂停 \d{2}:\d{2}–\d{2}:\d{2}$/.test(t)).length === 2)
  await ask('POST', `/v1/meeting/${running}/end`, {})
  await call('/api/connector/disconnect', { method: 'POST' })
  await until('shut', shut)
  assert.equal((await (await call('/api/meeting/start', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })).json()).error, 'consent_required')
  // ---- What lies over a card, or takes the front, turns its buttons off; a second's clear sight turns them on. ----
  const say = async (word) => { server.stdin.write(`${word}\n`); await pause(300) }
  const armedIs = (kind) => dialog(kind).getAttribute('data-armed')
  await askAgain()
  await call('/api/meeting/start', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{"consent":true}' })
  await say('say')
  await call('/api/meeting/end', { method: 'POST' })
  await page.reload()
  await page.locator('button.navlink', { hasText: '会议' }).click()
  await page.locator('.hist-item').first().click()
  await page.locator('.spk-chip').first().waitFor()
  const overlays = [
    ['a confirm dialog', () => page.locator('.hist-item button[title="删除"]').first().dispatchEvent('click'), '.modal .m-btns'],  // the ✕ shows on hover only
    ['the speaker panel', () => page.locator('.spk-chip').first().click(), '.spk-sheet'],
  ]
  const coveredByEach = async (kind, untouched) => {
    for (const [name, open, overlay] of overlays) {
      await ready(kind).waitFor()
      await open()
      await page.locator(overlay).waitFor()
      await until(`off under ${name}`, async () => (await armedIs(kind)) === 'false')
      await pause(1400)
      assert.equal(await armedIs(kind), 'false', `still off under ${name}`)
      // A place on the yes button where only the dimmed background lies over it: a double
      // click there closes what covers the card and lands its second half on the button.
      // The speaker panel is wider than the card: close it, then click where the button is.
      const { spot, middle } = await dialog(kind).locator('.answer-yes').evaluate((el) => {
        const box = el.getBoundingClientRect()
        const y = box.top + box.height / 2
        const middle = { x: box.left + box.width / 2, y }
        for (let x = box.left + 4; x < box.right - 3; x += 4) if (/backdrop/.test(document.elementFromPoint(x, y)?.className)) return { spot: { x, y }, middle }
        return { spot: null, middle }
      })
      assert.equal(Boolean(spot), name !== 'the speaker panel', name)
      if (spot) await page.mouse.click(spot.x, spot.y)
      else await page.locator(`${overlay} .drawer-x`).click()
      await pause(120)
      const at = spot || middle
      await page.mouse.click(at.x, at.y)
      assert.equal(await page.locator(overlay).count(), 0, `${name}: closed by the first`)
      await pause(300)
      await untouched(name)
    }
    await ready(kind).waitFor()
  }
  oneTimeFile()
  await say('orca')
  await until('the port', async () => !(await shut()))
  rmSync(pairs, { recursive: true }); mkdirSync(pairs, { mode: 0o700 })
  const fourth = await begin()
  const connectionNow = async () => (await (await call('/api/connector/state')).json()).connection
  await coveredByEach('connector-pair', async (name) => assert.equal(await connectionNow(), null, `${name}: connected by a double click`))
  // A press elsewhere, and a window that is not in front.
  await page.mouse.click(5, 5)
  assert.equal(await armedIs('connector-pair'), 'false')
  await ready('connector-pair').waitFor()
  await page.evaluate(() => { document.hasFocus = () => false })
  await until('off behind another window', async () => (await armedIs('connector-pair')) === 'false')
  await pause(1400)
  assert.equal(await armedIs('connector-pair'), 'false')
  await page.evaluate(() => { delete document.hasFocus })
  const back = Date.now()
  await ready('connector-pair').waitFor()
  assert.ok(Date.now() - back >= 900, 'counted again from the front')
  await ready('connector-pair').locator('.answer-yes').click()
  connection = fourth.hello.pair_id
  key = Buffer.from(fourth.proof('deban-connector-key'), 'hex')
  await until('connected', async () => (await ask('GET', '/v1/status')).status === 200)
  const again_ = await askStart()
  await coveredByEach('connector-start', async (name) => assert.equal(await statusOf(again_.request), 'waiting', `${name}: started by a double click`))
  await ready('connector-start').locator('.answer-yes').click()
  await until('started', async () => (await statusOf(again_.request)) === 'started')

  // ---- A pause the plugin made can be ended here, by hand, whatever became of the plugin. ----
  const resume = page.locator('.resume-app-pause')
  const mode = async () => (await (await call('/api/status')).json()).state
  const mine = (await ask('GET', '/v1/status')).body.meeting
  assert.equal(await resume.count(), 0)
  await ask('POST', `/v1/meeting/${mine}/pause`, {})
  await resume.waitFor()
  await call('/api/connector/disconnect', { method: 'POST' })
  await pause(500)
  await settled()
  await page.screenshot({ path: join(out, 'resume.png') })
  await resume.click()
  await until('resumed', async () => (await mode()) === 'recording')
  await until('button gone', async () => (await resume.count()) === 0)
  await call('/api/meeting/pause', { method: 'POST' })   // not a plugin's pause: no button for it
  await pause(500)
  assert.equal(await resume.count(), 0)
  await call('/api/meeting/resume', { method: 'POST' })
  // The Mac app's Dock icon was clicked: the meeting, with its End button, whatever was open.
  await page.locator('.nav-foot button.navlink').click()
  await page.evaluate(() => window.dispatchEvent(new Event('deban-show-meeting')))
  await page.locator('.settings-dialog').waitFor({ state: 'detached' })
  await page.getByRole('button', { name: '结束会议' }).first().waitFor()
  await call('/api/meeting/end', { method: 'POST' })

  // ---- What the person is told when the computer gets in the way. ----
  const settings = async () => { await page.locator('.nav-foot button.navlink').click() }
  const closeSettings = () => page.locator('.settings-dialog .drawer-x').click()
  await askAgain()
  await say('squat')
  oneTimeFile()
  await say('orca')
  await settings()
  await page.locator('[data-notice="port-busy"]').waitFor()
  assert.equal(await page.locator('[data-consent]').count(), 0)
  await settled()
  await page.screenshot({ path: join(out, 'port-busy.png') })
  await closeSettings()
  await say('unsquat')
  await say('orca')
  await until('the port', async () => !(await shut()))
  rmSync(pairs, { recursive: true }); mkdirSync(pairs, { mode: 0o700 })
  await begin()
  await say('disk-full')
  await ready('connector-pair').locator('.answer-yes').click()
  await ready('not_saved').waitFor()
  assert.equal(await connectionNow(), null)
  await settled()
  await page.screenshot({ path: join(out, 'not-saved.png') })
  await ready('not_saved').locator('.answer-yes').click()
  await say('disk-ok')
  const fifth = await begin()
  await ready('connector-pair').locator('.answer-yes').click()
  connection = fifth.hello.pair_id
  key = Buffer.from(fifth.proof('deban-connector-key'), 'hex')
  await until('connected', async () => (await ask('GET', '/v1/status')).status === 200)
  await say('disk-full')
  await askStart()
  await ready('connector-start').locator('.answer-stop').click()
  await ready('revoke_unsaved').waitFor()
  await settled()
  await page.screenshot({ path: join(out, 'revoke-unsaved.png') })
  await ready('revoke_unsaved').locator('.answer-yes').click()
  await settings()
  await page.locator('[data-notice="revoke-unsaved"]').waitFor()
  await say('disk-ok')
  await card.locator('button', { hasText: '撤销连接' }).click()
  await page.locator('.modal .m-btns button', { hasText: '撤销连接' }).click()
  await until('saved now', async () => (await page.locator('[data-notice="revoke-unsaved"]').count()) === 0)
  await closeSettings()
  // Little space: the meeting records without a backup copy, and says so.
  await say('low-space')
  await call('/api/meeting/start', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{"consent":true,"record":true}' })
  await page.locator('[data-notice="copy-stopped"]').waitFor()
  await say('unrecovered')
  await page.locator('[data-notice="unrecovered"]').waitFor()
  await settled()
  await page.screenshot({ path: join(out, 'banners.png') })
  await say('space-ok')
  await call('/api/meeting/end', { method: 'POST' })
  await until('banner gone', async () => (await page.locator('[data-notice="copy-stopped"]').count()) === 0)
  // The finished recording cannot be written and there is no copy of the sound: said
  // so, not "saved", once (1.0.4's notice; ours waits behind it), and until closed.
  await say('wav-full')
  for (const [spoken, words] of [[true, '文字还在'], [false, '这场的录音没有存下。']]) {
    await call('/api/meeting/start', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{"consent":true,"record":true}' })
    if (spoken) await say('say')
    await call('/api/meeting/end', { method: 'POST' })
    const banner = page.locator('[data-notice="recording-lost"]')
    await banner.waitFor()
    assert.match(await banner.innerText(), new RegExp(words))
    assert.equal(await page.locator('[data-notice="not-saved"]').count(), 0)
    assert.equal(await page.getByText('上一场会议已归档').count(), 0)
    await page.reload()                       // as for a window that was not on screen
    await banner.waitFor()
    if (spoken) await page.screenshot({ path: join(out, 'not-recorded.png') })
    await banner.locator('button.ghost').click()
    await until('closed', async () => (await banner.count()) === 0)
    await page.reload()
    await page.locator('.sidenav').waitFor()
    await pause(800)
    assert.equal(await page.locator('[data-notice="recording-lost"], [data-notice="not-saved"]').count(), 0)
  }
  // With the sound still in the copy it is not called unsaved, whole or only the first part.
  for (const [word, reason, words] of [['heard', 'in_copy', '备份还在'], ['heard-in-part', 'in_copy_part', '备份里只有前面一部分']]) {
    await call('/api/meeting/start', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{"consent":true,"record":true}' })
    await say(word)
    await call('/api/meeting/end', { method: 'POST' })
    const banner = page.locator(`[data-notice="not-saved"][data-reason="${reason}"]`)
    await banner.waitFor()
    assert.match(await banner.innerText(), new RegExp(words))
    assert.equal(await page.locator('[data-notice="recording-lost"]').count(), 0)
    await page.screenshot({ path: join(out, `${reason}.png`) })
    await banner.locator('button.ghost').click()
    await until('closed', async () => (await banner.count()) === 0)
  }
  await say('wav-ok')
  // The Mac app with its first-use guide not done: a running meeting is shown all the same.
  await page.addInitScript(() => { window.__DEBAN_DESKTOP__ = true })
  await page.route('**/api/desktop/onboarding*', (route) => route.fulfill({ json: { completed: false } }))
  await page.reload()
  await page.locator('.onboard').waitFor()
  await call('/api/meeting/start', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{"consent":true}' })
  await page.locator('button.end-btn').waitFor()
  await call('/api/meeting/end', { method: 'POST' })
  await page.locator('.onboard').waitFor()

  // The computer's sound through the system audio permission: what the window says
  // when it is not being recorded. The Mac app's bridge is made up.
  const mac = await context.newPage()
  mac.on('pageerror', (e) => errors.push(e.message))
  await mac.addInitScript(() => {
    window.__asked = []
    window.__state = { mic: false, micDenied: false, screen: null, computer: null, screenGranted: true }
    window.webkit = { messageHandlers: { debanPermissions: { postMessage: async (what) => {
      window.__asked.push(what)
      if (what === 'computer') window.__state.computer = window.__answer === true
      if (what === 'useSystemAudio') { window.__state.oldWayChosen = false; window.__state.screen = null; window.__state.computer = null }
      if (what.startsWith('prepareSound') && window.__hold) await new Promise((resolve) => { window.__release = resolve })
      return { ...window.__state }
    } } } }
  })
  await mac.goto(`${BASE}/`)
  const micMeeting = () => call('/api/meeting/start', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{"consent":true,"mic":true}' })
  await mac.locator('.sidenav').waitFor()
  await micMeeting()
  const computer = mac.locator('[data-notice="computer-sound"]')
  await say('sound computer-waiting')
  await computer.waitFor()
  assert.match(await computer.innerText(), /macOS 正在询问能不能录系统音频/)
  await pause(500)
  assert.equal(await computer.locator('button').count(), 0)            // nothing to press while macOS asks
  await say('sound computer-lost')
  assert.equal(await computer.locator('button').count(), 0)            // nor while it is being joined again
  await say('sound computer-unsure')
  await computer.locator('[data-action="old-way"]').waitFor()          // screen recording was given before
  assert.equal(await computer.locator('button', { hasText: '改用录屏权限录电脑声音' }).count(), 1)
  await say('sound computer-denied')
  assert.match(await computer.innerText(), /现在只录麦克风/)
  assert.match(await computer.innerText(), /打开 Deban。/)                   // the name the system lists, from the app itself
  assert.doesNotMatch(await mac.locator('body').innerText(), /\{app\}|Deban Meeting/)
  await mac.screenshot({ path: join(out, 'computer-denied.png') })
  const pressed = () => mac.evaluate(() => window.__asked.filter((w) => !['status', 'onboardingDone'].includes(w)))  // said by the page itself
  assert.deepEqual(await pressed(), [])                                 // nothing is pressed for the person
  await computer.locator('button', { hasText: '打开系统设置' }).click()
  await computer.locator('[data-action="old-way"]').click()
  await until('pressed', async () => (await pressed()).includes('useScreenAudio'))
  await say('sound screen-chosen')
  await until('no longer missing', async () => (await computer.count()) === 0)
  await say('sound mic-missing')
  await mac.locator('[data-notice="microphone-sound"]').waitFor()
  await say('sound computer-lost')                                     // both gone: nothing claims the microphone
  await computer.waitFor()
  assert.equal(await computer.innerText(), '电脑声音断了，正在重新接上。接上之前录不到声音。')
  await say('sound computer-denied')
  assert.match(await computer.innerText(), /麦克风也没在录，现在什么都没录到/)
  await say('sound computer-lost')
  await say('sound mic-ok')
  await until('the microphone is back', async () => (await mac.locator('[data-notice="microphone-sound"]').count()) === 0)
  assert.match(await computer.innerText(), /现在只录麦克风/)
  await say('sound computer-ok')
  await say('sound mic-missing')
  await mac.locator('[data-notice="microphone-sound"]').waitFor()
  // Still not back after several tries: it goes on trying, and screen recording is offered, not taken.
  await say('sound computer-stuck')
  await computer.locator('[data-action="old-way"]').waitFor()
  assert.match(await computer.innerText(), /^电脑声音断了，正在重新接上。接上之前录不到声音。/)
  assert.equal(await computer.locator('button').count(), 1)
  await say('sound computer-lost')
  await until('offered only once it has stayed', async () => (await computer.locator('button').count()) === 0)
  await call('/api/meeting/end', { method: 'POST' })
  await until('gone with the meeting', async () => (await mac.locator('[data-notice="microphone-sound"], [data-notice="computer-sound"]').count()) === 0)
  await mac.locator('.sidenav nav .navlink').nth(0).click()
  await mac.locator('.hist-item [data-missing="computer"]').first().waitFor()
  await mac.locator('.hist-item [data-missing="microphone"]').first().waitFor()
  // Someone who never gave screen recording is not offered it.
  await mac.addInitScript(() => { window.__state.screenGranted = false })
  await mac.reload()
  await mac.locator('.sidenav').waitFor()
  await micMeeting()
  await say('sound computer-denied')
  await computer.waitFor()
  await pause(500)
  assert.equal(await computer.locator('[data-action="old-way"]').count(), 0)
  await say('sound computer-stuck')
  await pause(500)
  assert.equal(await computer.locator('button').count(), 0)
  await call('/api/meeting/end', { method: 'POST' })
  await until('gone', async () => (await computer.count()) === 0)
  // Started in the window while macOS has not been answered: it waits, and says so.
  await mac.locator('.sidenav nav .navlink').nth(0).click()
  await mac.evaluate(() => { window.__hold = true })
  await mac.getByRole('button', { name: '录会议' }).click()
  const asking = mac.locator('[data-notice="asking-sound"]')
  for (let i = 0; i < 8 && !(await asking.count()); i++) {
    await pause(600)
    const yes = mac.locator('[data-consent] button.answer-yes, [data-consent] button.primary').first()
    if (await yes.count() && await yes.isEnabled()) await yes.click()
  }
  await asking.waitFor()
  assert.match(await asking.innerText(), /答完开始录音/)
  await pause(800)
  assert.equal(await mac.locator('button.end-btn').count(), 0)           // nothing begins before the answers
  assert.equal(await computer.count(), 0)
  await mac.screenshot({ path: join(out, 'asking-sound.png') })
  await mac.evaluate(() => { window.__hold = false; window.__release() })
  await mac.locator('button.end-btn').waitFor()
  assert.equal(await asking.count(), 0)
  await call('/api/meeting/end', { method: 'POST' })
  await until('ended', async () => (await mac.locator('button.end-btn').count()) === 0)
  // Settings: the way back is there only for someone who chose the old way.
  const openSettings = () => mac.locator('.nav-foot button.navlink').click()
  await openSettings()
  await mac.locator('[data-setting="screen-permission"]').waitFor()
  await until('the new words', async () => /电脑声音权限/.test(await mac.locator('[data-setting="screen-permission"]').innerText()))
  assert.equal(await mac.locator('[data-setting="old-way"]').count(), 0)
  await mac.locator('.settings-dialog .drawer-x').click()
  await mac.evaluate(() => { window.__state.oldWayChosen = true; window.__state.screen = true; delete window.__state.computer })
  await openSettings()
  const wayBack = mac.locator('[data-setting="old-way"]')
  await wayBack.waitFor()
  assert.match(await mac.locator('[data-setting="screen-permission"]').innerText(), /录屏/)
  await mac.screenshot({ path: join(out, 'old-way.png') })
  await wayBack.locator('button', { hasText: '改用新方式' }).click()
  await until('back', async () => (await wayBack.count()) === 0)
  assert.equal((await pressed()).includes('useSystemAudio'), true)
  await mac.locator('.settings-dialog .drawer-x').click()
  // The first-use guide: the system audio step, refused then allowed.
  await mac.addInitScript(() => { window.__DEBAN_DESKTOP__ = true })
  await mac.route('**/api/desktop/onboarding*', (route) => route.fulfill({ json: { completed: false } }))
  await mac.reload()
  await mac.evaluate(() => { window.__state.computer = null; window.__state.screen = null })
  const step = mac.locator('.ob-step', { hasText: '电脑声音' })
  await step.getByRole('switch', { name: '电脑声音' }).click()
  await step.locator('button', { hasText: '打开设置' }).waitFor()
  assert.match(await step.innerText(), /仅系统录音/)
  await mac.screenshot({ path: join(out, 'guide-computer.png') })
  await mac.evaluate(() => { window.__answer = true })
  await step.getByRole('switch', { name: '电脑声音' }).click()  // tried again
  await until('allowed', async () => (await mac.locator('.ob-step.ok', { hasText: '电脑声音' }).count()) === 1)
  assert.equal((await mac.evaluate(() => window.__asked)).includes('screen'), false)   // screen recording is never asked for
  await mac.close()
  assert.deepEqual(errors, [])
  console.log('connector e2e passed')
} finally {
  await browser?.close()
  if (server.exitCode === null) {
    const gone = new Promise((r) => server.once('exit', r))
    server.kill()
    await gone
  }
  rmSync(dir, { recursive: true, force: true })
}
