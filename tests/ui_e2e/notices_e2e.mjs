// What the window says when something did not happen: no captions yet, a voice
// not recorded, an alert, a reply or a summary that did not come. In a headless
// browser against tests/ui_e2e/notices_server.py. Not part of CI. From the
// repository root:
//
//   npm --prefix ui ci && npm --prefix ui run build
//   node tests/ui_e2e/notices_e2e.mjs <screenshot-directory>
import { spawn } from 'node:child_process'
import { createRequire } from 'node:module'
import { mkdtempSync, mkdirSync, rmSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import assert from 'node:assert/strict'
import { authorised, launchCodes, openWindow } from './access.mjs'
import { STATUS_STRINGS } from '../../ui/src/statusStrings.js'
import { CAPTURE_STRINGS } from '../../ui/src/captureStrings.js'

const root = resolve(import.meta.dirname, '../..')
const { chromium } = createRequire(join(root, 'ui/package.json'))('playwright')
const out = resolve(process.argv[2] || join(tmpdir(), 'deban-notice-screenshots'))
mkdirSync(out, { recursive: true })
const python = process.env.PYTHON || join(root, '.venv/bin/python')
const PORT = Number(process.env.E2E_PORT || 28767)
const BASE = `http://127.0.0.1:${PORT}`
const APP = readFileSync(join(root, 'app/appname.txt'), 'utf8').trim()  // the page puts it where the texts say {app}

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
        await page.locator(selector).filter({ hasText: text.replaceAll('{app}', APP) }).first().waitFor({ timeout: 15000 })
      }

      await openWindow(page, BASE, codes.E2E_CODE_BROWSER)
      // The switch follows the address until it is set by hand, and only then is it kept.
      const elsewhere = async () => (await (await call('/api/ai/less-thinking?base_url=https://api.example.com/v1')).json()).on
      const openForm = async () => {
        await page.locator('.nav-foot .navlink').click()
        await page.locator('.settings-dialog .subtab').nth(1).click()
      }
      const box = page.locator('.settings-dialog .ai-settings input[type=checkbox]')
      const address = page.locator('.settings-dialog .ai-settings input[type=url]')
      const stands = (on) => page.waitForFunction((v) => document.querySelector('.settings-dialog .ai-settings input[type=checkbox]')?.checked === v, on)
      const save = async () => {
        await page.locator('.settings-dialog .ai-actions button.primary').click()
        await page.locator('.settings-dialog .ai-status.success').waitFor()
      }
      await openForm()
      await stands(false)
      await address.fill('https://api.example.com/v1')
      await stands(true)
      await address.fill('http://127.0.0.1:9/v1')
      await stands(false)
      await save()
      assert.equal(await elsewhere(), true, 'saving does not turn a default into a choice')
      await box.click()
      await stands(true)
      await box.click()
      await stands(false)
      await address.fill('https://api.example.com/v1')
      await stands(false)  // set by hand: the address no longer moves it
      await address.fill('http://127.0.0.1:9/v1')
      await save()
      assert.equal(await elsewhere(), false, 'what was set by hand is kept')
      await page.locator('.settings-dialog .drawer-x').click()
      await test('old_alert')
      await page.locator('.start-btn').click()
      await page.locator('.live').waitFor()
      await page.waitForTimeout(2000)

      // What is said about the sound: nothing at first, then the one sentence that helps most.
      const hint = '[data-notice="sound-hint"]', S = CAPTURE_STRINGS[ui]
      assert.equal(await page.locator(hint).count(), 0)
      await page.locator('.col-title .col-act').first().waitFor()
      await test('age?seconds=16')  // both channels of this window are silent
      await shows(hint, S.hint_mic_silent)
      await shot('1-microphone-silent')
      await test('sound?channel=mic&level=0.002')
      await shows(hint, S.hint_no_voice)
      await shot('2-no-voice')
      await test('age?seconds=5')
      await shows(hint, S.hint_computer_not_heard)
      await shot('3-computer-not-heard')
      await page.evaluate(() => { window.__DEBAN_DESKTOP__ = true })
      await test('age?seconds=0')  // the window draws again with the next state it is told
      await shows(hint, T.captionCheckWindows)
      await shot('3b-computer-not-heard-windows')
      await test('sound')
      await page.locator(hint).filter({ hasText: S.hint_computer_not_heard }).waitFor({ state: 'detached' })
      await shot('3c-computer-heard')
      assert.equal(await page.locator(hint).count(), 1)  // still no caption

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
      await page.locator(hint).waitFor({ state: 'detached' })  // gone with the first caption
      await shot('6-alert-missed')

      // Thinking used up the room: asked once more, then the card says so and leads to the switch.
      await test('mode?kind=alert&value=length')
      await page.waitForTimeout(13000)  // a second name call, not a repeat of the first
      await test('say')
      const dead = page.locator('.iv-card.cancelled').filter({ hasText: T.cardOutOfRoom })
      await dead.waitFor({ timeout: 15000 })
      await shot('6b-out-of-room')
      await dead.getByRole('button', { name: T.openAiSettings }).click()
      const theSwitch = page.locator('.settings-dialog .ai-settings input[type=checkbox]')
      await theSwitch.waitFor()
      await page.waitForFunction(() => document.activeElement?.type === 'checkbox')
      assert.equal(await theSwitch.isChecked(), false, 'off for a server on this computer')
      assert.equal(await theSwitch.isDisabled(), false, 'it can be set during a meeting')
      await theSwitch.click()
      await page.waitForFunction(() => document.querySelector('.settings-dialog .ai-settings input[type=checkbox]').checked)
      assert.equal((await (await call('/api/ai/connection')).json()).less_thinking, true)
      await shot('6c-switch')
      assert.ok((await theSwitch.boundingBox()).width < 30, 'the box is not stretched across the form')
      // A connection that was not in use is checked again, and a failure is said, not "saved".
      await test('unchecked')
      await test('mode?kind=check&value=down')
      await theSwitch.click()
      await page.locator('.settings-dialog .ai-status.error').first().waitFor()
      assert.equal(await page.locator('.settings-dialog .ai-status.success').count(), 0)
      await shot('6c2-check-failed')
      await test('mode?kind=check&value=good')
      await theSwitch.click()
      await page.locator('.settings-dialog .ai-status.success').waitFor()
      assert.equal((await (await call('/api/ai/connection')).json()).available, true)
      await theSwitch.click()
      await page.waitForFunction(() => { const box = document.querySelector('.settings-dialog .ai-settings input[type=checkbox]'); return !box.checked && !box.matches(':disabled') })
      await page.locator('.settings-dialog .drawer-x').click()

      // The card lies beside or over "End meeting": its ✕ has to take a real click.
      const onTop = (selector) => page.evaluate((s) => {
        const box = document.querySelector(s).getBoundingClientRect()
        const at = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2)
        return at === document.querySelector(s) || document.querySelector(s).contains(at)
      }, selector)
      const covered = []
      for (const [width, height] of [[1200, 780], [1000, 700], [800, 600], [600, 600]]) {  // 1200×780: the Mac window
        await page.setViewportSize({ width, height })
        await page.waitForTimeout(300)
        if (!(await onTop('.end-btn'))) covered.push(`${width}×${height}`)
        assert.ok(await onTop('.iv-dock .iv-card .x'), `nothing lies over the ✕ at ${width}×${height}`)
        if (width < 800) {  // a narrow window: the card has its own room under the captions
          const captions = await page.locator('.live-body .tr-col').boundingBox()
          const dock = await page.locator('.iv-dock').boundingBox()
          assert.ok(captions.y + captions.height <= dock.y + 1, `the card lies over no caption at ${width}×${height}`)
        }
        if (ui === 'zh') await shot(`6e-card-${width}`)
      }
      await page.setViewportSize({ width: 1200, height: 780 })
      await page.waitForTimeout(300)
      const x = await page.locator('.iv-dock .iv-card .x').boundingBox()
      await page.mouse.click(x.x + x.width / 2, x.y + x.height / 2)
      await page.locator('.iv-dock').waitFor({ state: 'detached' })
      for (const [width, height] of [[600, 600], [800, 600], [1200, 780], [1280, 860]]) {
        await page.setViewportSize({ width, height })
        await page.waitForTimeout(300)
        assert.ok(await onTop('.end-btn'), `"End meeting" can be pressed once the card is closed, at ${width}×${height}`)
      }
      console.log(ui, 'card over "End meeting" at', covered.join(' ') || 'no size tried', '; ✕ closes it: true')
      await page.locator('[data-notice="alert-missed"] button').click()
      await page.locator('.settings-dialog .ai-settings').waitFor()
      await page.locator('.settings-dialog .drawer-x').click()
      await test('event?kind=translation_missed')
      await shows('[data-notice="translation-missed"]', T.translationMissed)
      await shot('6d-translation-missed')

      // A card whose answer and failure are both lost does not wait for ever.
      // In a context of its own: a made-up clock is the whole context's, and would take this
      // page's timers with it, the one that puts a cancelled card away among them.
      const other = await browser.newContext({ viewport: { width: 1280, height: 860 }, storageState: await context.storageState() })
      const late = await other.newPage()
      await late.clock.install()
      await late.goto(BASE)
      await late.locator('.live').waitFor()
      await late.waitForTimeout(1500)
      await test('event?kind=intervention_pre&uid=990001')
      await late.locator('.iv-card.pending').waitFor()
      await late.clock.fastForward('03:01')
      await late.locator('.iv-card.cancelled').waitFor()
      assert.equal(await late.locator('.iv-card.pending:not(.cancelled)').count(), 0)
      await other.close()
      await test('event?kind=intervention_cancel&uid=990001')
      // Cancelled with nothing to say, the card goes by itself after a moment (2.6 s): waited
      // for, since pressing its ✕ is a race with that.
      await page.locator('.iv-dock').waitFor({ state: 'detached' })
      await test('mode?kind=alert&value=good')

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
      await page.locator('.navlink').nth(0).click()  // the calendar page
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
      await page.locator('.navlink').nth(0).click()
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
      await page.locator('.navlink').nth(0).click()  // the calendar page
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
