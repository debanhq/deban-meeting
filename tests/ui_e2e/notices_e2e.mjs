// What the window says when something did not happen: no captions yet, a voice
// not recorded, an alert, a reply or a summary that did not come. In a headless
// browser against tests/ui_e2e/notices_server.py. Not part of CI. From the
// repository root:
//
//   npm --prefix ui ci && npm --prefix ui run build
//   node tests/ui_e2e/notices_e2e.mjs <screenshot-directory>
import { spawn } from 'node:child_process'
import { createRequire } from 'node:module'
import { mkdtempSync, mkdirSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import assert from 'node:assert/strict'
import { authorised, launchCodes, openWindow } from './access.mjs'
import { STATUS_STRINGS } from '../../ui/src/statusStrings.js'

const root = resolve(import.meta.dirname, '../..')
const { chromium } = createRequire(join(root, 'ui/package.json'))('playwright')
const out = resolve(process.argv[2] || join(tmpdir(), 'deban-notice-screenshots'))
mkdirSync(out, { recursive: true })
const python = process.env.PYTHON || join(root, '.venv/bin/python')
const PORT = Number(process.env.E2E_PORT || 28767)
const BASE = `http://127.0.0.1:${PORT}`

async function serve(dir, env) {
  const codes = launchCodes()
  const server = spawn(python, [join(root, 'tests/ui_e2e/notices_server.py')], {
    env: { ...process.env, MC_DATA_DIR: join(dir, 'data'), HOME: dir, XDG_DATA_HOME: join(dir, 'xdg'),
           MC_PORT: String(PORT), HF_HUB_OFFLINE: '1', PYTHONDONTWRITEBYTECODE: '1', ...codes, ...env },
    stdio: ['ignore', 'ignore', process.env.E2E_LOG ? 'inherit' : 'ignore'],
  })
  for (let i = 0; i < 300; i++) {
    if (server.exitCode !== null) throw new Error('test server exited')
    try { if ((await fetch(`${BASE}/health`)).ok) return { server, codes, call: await authorised(BASE, codes.E2E_CODE_SCRIPT) } } catch {}
    await new Promise((r) => setTimeout(r, 200))
  }
  throw new Error('test server did not start')
}

const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined, args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream', '--mute-audio'] })
try {
  for (const ui of ['zh', 'zh-Hant', 'ja', 'en']) {
    const T = STATUS_STRINGS[ui]
    const dir = mkdtempSync(join(tmpdir(), 'deban-e2e-'))
    const { server, codes, call } = await serve(dir, { UI_LANG: ui })
    const context = await browser.newContext({ viewport: { width: 1280, height: 860 } })
    try {
      await context.addInitScript((lang) => {
        localStorage.setItem('mc_ui', lang)
        localStorage.setItem('iv_reply_open', '1')
        const fake = () => Promise.resolve(new AudioContext().createMediaStreamDestination().stream)
        navigator.mediaDevices.getDisplayMedia = fake
        navigator.mediaDevices.getUserMedia = fake
      }, ui)
      const page = await context.newPage()
      const errors = []
      page.on('pageerror', (e) => errors.push(String(e)))
      page.on('request', (r) => { if (!r.url().startsWith(BASE) && !/^(data|blob):/.test(r.url())) errors.push('external request ' + r.url()) })
      const shot = (step) => page.screenshot({ path: join(out, `${ui}-${step}.png`), animations: 'disabled' })
      const test = async (path) => (await call('/__test/' + path)).json()
      const shows = async (selector, text) => {
        await page.locator(selector).filter({ hasText: text }).first().waitFor({ timeout: 15000 })
      }

      await openWindow(page, BASE, codes.E2E_CODE_BROWSER)
      await test('old_alert')
      await page.locator('.start-btn').click()
      await page.locator('.live').waitFor()
      await page.waitForTimeout(2000)

      // No captions: nothing before 30 seconds, then by whether there is sound.
      assert.equal(await page.locator('[data-notice^="no-captions"]').count(), 0)
      await page.locator('.col-title .col-act').first().waitFor()
      await test('age?seconds=31')
      await shows('[data-notice="no-captions-B"]', T.captionHintB)
      await shot('1-no-sound')
      await page.evaluate(() => { window.__DEBAN_DESKTOP__ = true })
      await shows('[data-notice="no-captions-B"]', T.captionCheckWindows)
      await shot('2-no-sound-windows')
      await test('sound')
      await shows('[data-notice="no-captions-C"]', T.captionHintC)
      assert.equal(await page.locator('.empty-check').count(), 0)
      await shot('3-sound-no-speech')

      // The microphone.
      await test('microphone?problem=denied')
      await shows('[data-notice="mic"]', T.micDeniedWindows)
      await shot('4-mic-denied-windows')
      await page.evaluate(() => { window.__DEBAN_DESKTOP__ = false; window.webkit = { messageHandlers: { debanPermissions: {} } } })
      await shows('[data-notice="mic"]', T.micMac)
      await shot('5-mic-mac')
      await page.evaluate(() => { delete window.webkit })
      await test('microphone')
      await page.locator('[data-notice="mic"]').waitFor({ state: 'detached' })

      // An alert that fails: its card, and the banner that names the switch.
      await test('mode?kind=alert&value=timeout')
      await test('say')
      await shows('[data-notice="alert-missed"]', T.alertThinkLessHint)
      assert.equal(await page.locator('[data-notice^="no-captions"]').count(), 0, 'the hint stays after captions')
      await shot('6-alert-missed')

      // A reply in another attitude that does not come.
      await test('mode?kind=alert&value=good')
      await test('mode?kind=stances&value=timeout')
      await page.waitForTimeout(13000)  // a second name call, not a repeat of the first
      await test('say')
      const card = page.locator('.iv-card:not(.pending):not(.cancelled)')
      await card.waitFor()
      await page.waitForTimeout(1500)
      await card.locator('.segctl button').first().click()
      await shows('.iv-card .reply', T.stanceFailed)
      await shot('7-stance-failed')

      // The summary is refused: the meeting says why, and it can be made again.
      await test('mode?kind=summary&value=refused')
      await page.locator('.end-btn').click()
      await page.locator('.modal button.primary, .modal button.danger').first().click()
      await shows('.toast', T.summaryFailedToast)
      await shot('8-ended-summary-failed')
      await page.locator('.navlink').nth(1).click()
      await page.locator('.hist-item').filter({ hasNotText: 'old meeting' }).first().click()
      await shows('[data-notice="summary-failed"]', T.summaryReason_rejected)
      await shows('[data-notice="summary-failed"]', T.transcriptUnaffected)  // not recorded, the default
      await shot('9-history-summary-failed')
      await test('mode?kind=summary&value=good')
      await page.locator('[data-notice="summary-failed"] button').click()
      await page.locator('[data-notice="summary-failed"]').waitFor({ state: 'detached', timeout: 20000 })
      await shows('.hd-right', '資料の締め切りは金曜日')
      await shot('10-history-summary-made')

      // An old alert with a reply that never came.
      await page.locator('.hist-item').filter({ hasText: 'old meeting' }).click()
      await page.locator('.mini-iv.hist .h').click()
      await page.locator('.mini-iv.hist .segctl button').first().click()
      await shows('.mini-iv.hist .reply', T.stanceFailed)
      await shot('11-history-old-stance')

      // The database takes no lines: they are on screen, and the banner stays
      // until they are written.
      await page.locator('.navlink').nth(0).click()
      await page.locator('.navlink').nth(1).waitFor()
      await page.locator('.start-btn').click()
      await page.locator('.live').waitFor()
      await page.waitForTimeout(1500)
      await test('refuse')
      await test('say')
      await shows('[data-notice="unsaved"]', T.unsavedBanner(3))
      await page.locator('.cap').nth(2).waitFor()
      assert.equal(await page.locator('.cap .edit-btn').count(), 0, 'a line not yet saved cannot be changed')
      await shot('12-unsaved')
      await test('refuse?on=0')
      await page.locator('[data-notice="unsaved"]').waitFor({ state: 'detached', timeout: 15000 })
      await page.locator('.cap .edit-btn').first().waitFor({ state: 'attached' })
      assert.equal(await page.locator('.cap').count(), 3, 'each line once')

      // Ended while lines are still unsaved: not "archived".
      await test('mode?kind=alert&value=good')
      await test('refuse')
      await test('say')
      await page.locator('.end-btn').click()
      await page.locator('.modal button.primary, .modal button.danger').first().click()
      await shows('.toast', T.unsavedDoneToast(3))
      await shows('[data-notice="unsaved"]', T.unsavedBanner(3))
      await shot('13-ended-unsaved')

      // A meeting that could not be written is not reported as archived.
      await test('refuse?on=0')
      await page.locator('[data-notice="unsaved"]').waitFor({ state: 'detached', timeout: 15000 })
      // Its summary lacks those lines: incomplete, not "not made" and not "unaffected".
      await page.locator('.navlink').nth(1).click()
      await page.locator('.hist-item').filter({ hasNotText: 'old meeting' }).first().click()
      await shows('[data-notice="summary-failed"]', T.summaryIncompleteTitle)
      await shows('[data-notice="summary-failed"]', T.summaryReason_unsaved)
      const incomplete = await page.locator('[data-notice="summary-failed"]').innerText()
      assert.ok(!incomplete.includes(T.summaryUnaffected) && !incomplete.includes(T.summaryFailedTitle), incomplete)
      await shot('13b-summary-incomplete')
      await page.locator('.navlink').nth(0).click()
      await page.waitForTimeout(10000)  // the earlier floating messages have gone
      await page.locator('.start-btn').click()
      await page.locator('.live').waitFor()
      await page.waitForTimeout(1500)
      await test('break_archive')
      await page.locator('.end-btn').click()
      await page.locator('.modal button.primary, .modal button.danger').first().click()
      await shows('[data-notice="ended-early"][data-reason="not_saved"]', T.ended_not_saved)
      assert.equal(await page.locator('.toast').count(), 0, 'nothing says it was saved')
      await shot('14-not-saved')
      await test('break_archive?on=0')
      await page.locator('.navlink').nth(1).click()
      await page.locator('.navlink').nth(0).click()
      await page.locator('.start-btn').click()
      await page.locator('.live').waitFor()
      await page.waitForTimeout(1500)
      await test('refuse')
      await test('say')

      // Quitting meanwhile says what is left, and can be told not to wait.
      await test('quit')
      await shows('[data-notice="quitting"]', T.quitWaitLeft(3))
      await shot('15-quitting')
      await page.locator('[data-notice="quitting"] button').filter({ hasText: T.quitNow }).click()
      for (let i = 0; i < 50 && !(await test('hurried')).hurried; i++) await page.waitForTimeout(100)
      assert.equal((await test('hurried')).hurried, true)

      assert.deepEqual(errors, [])
      console.log(ui, 'ok')
    } finally {
      await context.close()
      server.kill('SIGINT')
      await new Promise((r) => server.once('exit', r))
      rmSync(dir, { recursive: true, force: true })
    }
  }
} finally {
  await browser.close()
}
