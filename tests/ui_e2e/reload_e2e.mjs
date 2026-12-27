// Reloading the window during a meeting. In the desktop app the service records,
// so the meeting goes on and the page takes it up again; in a browser the page
// records, so the meeting ends as before. In a headless browser against
// tests/ui_e2e/notices_server.py. Not part of CI. From the repository root:
//
//   npm --prefix ui ci && npm --prefix ui run build
//   node tests/ui_e2e/reload_e2e.mjs
import { spawn } from 'node:child_process'
import { createRequire } from 'node:module'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import assert from 'node:assert/strict'
import { authorised, launchCodes, openWindow } from './access.mjs'
import { CAPTURE_STRINGS } from '../../ui/src/captureStrings.js'

const root = resolve(import.meta.dirname, '../..')
const { chromium } = createRequire(join(root, 'ui/package.json'))('playwright')
const python = process.env.PYTHON || join(root, '.venv/bin/python')
const PORT = Number(process.env.E2E_PORT || 28768)
const BASE = `http://127.0.0.1:${PORT}`
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const step = (text) => console.log('ok -', text)

async function until(read, want, what) {
  let got
  for (const end = Date.now() + 30_000; Date.now() < end; await sleep(100)) {
    got = await read()
    if (want(got)) return got
  }
  assert.fail(`${what}: ${JSON.stringify(got)}`)
}

async function app(browser, desktop, body) {
  const dir = mkdtempSync(join(tmpdir(), 'deban-e2e-'))
  const codes = launchCodes()
  const server = spawn(python, [join(root, 'tests/ui_e2e/notices_server.py')], {
    env: { ...process.env, MC_DATA_DIR: join(dir, 'data'), HOME: dir, XDG_DATA_HOME: join(dir, 'xdg'), MC_PORT: String(PORT),
           HF_HUB_OFFLINE: '1', PYTHONDONTWRITEBYTECODE: '1', UI_LANG: 'en', E2E_DESKTOP: desktop ? '1' : '', ...codes },
    stdio: ['ignore', 'ignore', process.env.E2E_LOG ? 'inherit' : 'ignore'],
  })
  const context = await browser.newContext({ viewport: { width: 1280, height: 860 } })
  try {
    let call
    for (let i = 0; i < 300 && !call; i++) {
      if (server.exitCode !== null) throw new Error('test server exited')
      try { if ((await fetch(`${BASE}/health`)).ok) call = await authorised(BASE, codes.E2E_CODE_SCRIPT) } catch {}
      if (!call) await sleep(200)
    }
    await context.addInitScript((desktop) => {
      try { localStorage.setItem('mc_ui', 'en') } catch {}  // the new tab's blank page has none
      if (desktop) { window.__DEBAN_DESKTOP__ = true; return }
      if (!navigator.mediaDevices) return  // the blank page again
      const fake = () => Promise.resolve(new AudioContext().createMediaStreamDestination().stream)
      navigator.mediaDevices.getDisplayMedia = fake
      navigator.mediaDevices.getUserMedia = fake
    }, desktop)
    const posts = []
    const errors = []
    context.on('request', (r) => {
      if (!r.url().startsWith(BASE) && !/^(data|blob):/.test(r.url())) errors.push('external request ' + r.url())
      if (r.method() === 'POST') posts.push(new URL(r.url()).pathname)
    })
    context.on('page', (p) => p.on('pageerror', (e) => errors.push(String(e))))
    const json = async (path) => (await call(path)).json()
    // What a page connecting now is told.
    const state = async () => {
      const reader = (await call('/events')).body.getReader()
      const { value } = await reader.read()
      await reader.cancel()
      return JSON.parse(new TextDecoder().decode(value).split('\n\n')[0].slice(6))
    }
    const test = (path) => json('/__test/' + path)
    const page = await context.newPage()
    await openWindow(page, BASE, codes.E2E_CODE_BROWSER)
    await body({ context, page, state, test, json, posts })
    assert.deepEqual(errors, [])
  } finally {
    await context.close()
    server.kill('SIGKILL')
    await new Promise((r) => server.exitCode !== null || server.signalCode ? r() : server.on('exit', r))
    rmSync(dir, { recursive: true, force: true })
  }
}

async function start(page, state) {
  await page.locator('.start-btn').click()
  await page.locator('.live').waitFor()
  return (await until(state, (s) => s.state === 'recording', 'the meeting never started')).meeting_id
}
const end = async (page) => {
  await page.locator('.end-btn').click()
  await page.locator('.modal button.primary, .modal button.danger').first().click()
}
const captions = (page, n) => until(() => page.locator('.cap .jp').allTextContents(), (l) => l.length === n, `${n} captions`)
const seconds = async (page) => (await page.locator('.lh-timer').textContent()).split(':').reduce((a, b) => a * 60 + Number(b), 0)

const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined, args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream', '--mute-audio'] })
try {
  await app(browser, true, async ({ page, state, test, json, posts }) => {
    const mid = await start(page, state)
    await test('sound')
    await test('say')
    const lines = await captions(page, 3)
    await page.locator('.meeting-memo textarea').fill('bring the figures')
    await page.locator('.meeting-memo textarea').blur()
    await page.locator('.mini-iv').first().waitFor()
    await test('age?seconds=125')

    for (const time of [1, 2, 3]) {
      await page.reload()
      await page.locator('.live').waitFor()
      assert.deepEqual(await captions(page, 3), lines, 'each line once, as before')
      assert.ok(await seconds(page) >= 125, 'the clock goes on from where it was')
      assert.equal(await page.locator('.mini-iv').count(), 1, 'the alert once')
      await until(() => page.locator('.meeting-memo textarea').inputValue(), (v) => v === 'bring the figures', 'the note')
      const now = await state()
      assert.deepEqual([now.state, now.meeting_id], ['recording', mid])
    }
    assert.ok(!posts.includes('/api/meeting/end'), String(posts))
    assert.equal((await json(`/api/meeting/${mid}`)).utterances.length, 3)
    step('three reloads: the same meeting, with its lines, clock, alert and note once each')

    await page.locator('.mini-iv').first().click()
    await page.locator('.iv-card').waitFor()
    step('the alert opens again from the list')

    for (const [on, after] of [[false, 'off'], [true, 'on']]) {
      posts.length = 0
      await page.locator('.mic-toggle').click()
      await until(state, (s) => s.mic === on, `the microphone never went ${after}`)
      assert.deepEqual(posts, ['/api/meeting/mic'])
      await page.reload()
      await page.locator('.live').waitFor()
      await until(() => page.locator('.mic-toggle').getAttribute('class'), (c) => c.includes(' on') === on, `the switch shows ${after}`)
    }
    step('the microphone switch works on a reloaded page')

    // The first-run screen never stands in for a meeting, whatever went wrong asking.
    await page.route('**/api/desktop/onboarding', (route) => route.abort())
    await page.reload()
    await page.locator('.end-btn').waitFor()
    await page.unroute('**/api/desktop/onboarding')
    step('a reload that cannot ask about the first run still shows the meeting')

    await test('say')
    await captions(page, 6)
    await end(page)
    await until(state, (s) => s.state === 'idle' && !s.archiving.length, 'the meeting never ended')
    const saved = await json(`/api/meeting/${mid}`)
    assert.equal(saved.utterances.length, 6)
    assert.deepEqual((await json('/api/history')).map((m) => m.id), [mid], 'one meeting, and no other')
    assert.equal(await page.locator('[data-notice="ended-early"]').count(), 0)
    step('it goes on being captioned, and the end button ends it')
  })

  await app(browser, true, async ({ context, page, state, test }) => {
    await start(page, state)
    await test('say')
    await captions(page, 3)
    for (let i = 0; i < 8; i++) assert.deepEqual(await test('unseen'), { listening: true, ended: false })
    await page.close()
    let first
    await until(async () => (first = await test('unseen')), (r) => !r.listening, 'the closed page was never noticed')
    for (let i = 0; i < 4; i++) assert.deepEqual(await test('unseen'), { listening: false, ended: false })
    assert.deepEqual(await test('unseen'), { listening: false, ended: true })
    step('a meeting no page is connected to is ended at the sixth check')

    const next = await context.newPage()
    await next.goto(BASE + '/')
    await next.locator('[data-notice="ended-early"][data-reason="page_gone"]').filter({ hasText: CAPTURE_STRINGS.en.ended_page_gone }).waitFor()
    await next.locator('.start-btn').waitFor()
    step('the next window says why it ended')
  })

  await app(browser, false, async ({ page, state, json, posts }) => {
    await start(page, state)
    posts.length = 0
    await page.locator('.mic-toggle').click()
    await until(state, (s) => s.mic === false, 'the microphone never went off')
    await page.reload()
    await until(state, (s) => s.state === 'idle', 'the meeting went on without the page that records it')
    await page.locator('.start-btn').waitFor()
    assert.equal((await json('/api/history')).length, 1)
    step('in a browser, reloading ends the meeting as before')
  })
} finally {
  await browser.close()
}
