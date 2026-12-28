// What the walkthrough with a user found, gone through again in a headless browser
// against tests/ui_e2e/claims_server.py with a meeting of last year added. Not part of
// CI. From the repository root:
//
//   npm --prefix ui ci && npm --prefix ui run build
//   node tests/ui_e2e/walkthrough_e2e.mjs
import { spawn } from 'node:child_process'
import { createRequire } from 'node:module'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import assert from 'node:assert/strict'
import { authorised, launchCodes, openWindow } from './access.mjs'

const root = resolve(import.meta.dirname, '../..')
const { chromium } = createRequire(join(root, 'ui/package.json'))('playwright')
const python = process.env.PYTHON || join(root, '.venv/bin/python')
const PORT = Number(process.env.E2E_PORT || 28768)
const BASE = `http://127.0.0.1:${PORT}`

const dir = mkdtempSync(join(tmpdir(), 'deban-walkthrough-e2e-'))
const codes = launchCodes()
const server = spawn(python, [join(root, 'tests/ui_e2e/claims_server.py')], {
  env: { ...process.env, MC_DATA_DIR: join(dir, 'data'), HOME: dir, XDG_DATA_HOME: join(dir, 'xdg'),
         MC_PORT: String(PORT), HF_HUB_OFFLINE: '1', E2E_LAST_YEAR: '1', ...codes },
  stdio: ['ignore', 'ignore', 'inherit'],
})
const step = (text) => console.log('ok -', text)
let browser
try {
  let call
  for (let i = 0; i < 300 && !call; i++) {
    if (server.exitCode !== null) throw new Error('test server exited')
    try { if ((await fetch(`${BASE}/health`)).ok) call = await authorised(BASE, codes.E2E_CODE_SCRIPT) } catch {}
    if (!call) await new Promise((r) => setTimeout(r, 200))
  }
  const get = async (path) => (await call(`/api${path}`)).json()
  browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined, args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] })
  const context = await browser.newContext({ viewport: { width: 1280, height: 860 }, locale: 'zh-CN' })
  await context.addInitScript(() => {
    localStorage.setItem('mc_ui', 'zh')
    const fake = () => Promise.resolve(new AudioContext().createMediaStreamDestination().stream)
    navigator.mediaDevices.getDisplayMedia = fake
    navigator.mediaDevices.getUserMedia = fake
  })
  const page = await context.newPage()
  const errors = []
  page.on('pageerror', (e) => errors.push(String(e)))
  await openWindow(page, BASE, codes.E2E_CODE_BROWSER)

  const until = async (read, want, what) => {
    for (let i = 0; i < 100; i++) { const value = await read(); if (want(value)) return value; await page.waitForTimeout(100) }
    throw new Error(what)
  }
  const items = page.locator('.meetings .hist-item')
  const chosen = () => page.locator('.cal .cal-day.on').evaluateAll((all) => all.map((day) => day.dataset.day))
  const search = page.locator('.m-search input')
  await items.nth(1).waitFor()

  // --- a search is of every meeting, and the chosen day comes back after it ---
  const meetings = await get('/history')
  const recent = meetings.find((m) => m.title === 'Planning')
  const day = await page.evaluate((at) => { const d = new Date(at * 1000); const two = (n) => String(n).padStart(2, '0'); return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}` }, recent.started_at)
  const thisMonth = page.locator(`.cal button[data-day="${day}"]`)
  if (!(await thisMonth.count())) await page.locator('.cal [aria-label="上个月"]').click()  // just past midnight on the 1st
  await thisMonth.click()
  await until(() => items.count(), (n) => n === 1, 'the day alone was not listed')
  await search.fill('倉庫の鍵')
  await page.locator('.meetings .hist-item', { hasText: '去年の棚卸し' }).waitFor()
  assert.deepEqual(await chosen(), [], 'a day stayed chosen during a search')
  step('with a day chosen, a search finds a meeting of another day, and no day is marked')
  assert.match(await page.locator('.meetings .hist-item time').first().innerText(), /^\d{4}\/\d{1,2}\/\d{1,2} /)
  step('a result of another year says the year')
  await search.fill('')
  await until(chosen, (c) => c.length === 1 && c[0] === day, 'the chosen day did not come back')
  await until(() => items.count(), (n) => n === 1, 'the day was not listed again')
  step('clearing the search comes back to the chosen day')
  await thisMonth.click()

  // --- a day of another year is a whole date ----------------------------------
  const heading = page.locator('.hist-day').last()
  assert.match(await heading.innerText(), /^\d{4}年\d{1,2}月\d{1,2}日 周.$/)
  for (let i = 0; i < 12; i++) await page.locator('.cal [aria-label="上个月"]').click()
  assert.match(await heading.innerText(), /^\d{4}年\d{1,2}月\d{1,2}日 周.$/, 'with the calendar on that month')
  step('a day of last year has its year, month and day, whatever month the calendar shows')
  await page.locator('.cal-today').click()

  // --- the delete question says where the meeting goes ------------------------
  const row = page.locator('.meetings .hist-item', { hasText: '去年の棚卸し' })
  await row.hover()
  await row.locator('.acts button[aria-label="删除"]').click()
  assert.equal(await page.locator('.modal .m-msg').innerText(), '把会议「去年の棚卸し」移到最近删除？30 天内可恢复。')
  await page.locator('.modal .m-btns button').first().click()
  step('deleting a meeting says it goes to Recently deleted for 30 days')

  // --- where the text goes is said before agents are let in -------------------
  await page.locator('.nav-foot .navlink').click()
  const agents = page.locator('[data-setting="agent-search"]')
  await agents.waitFor()
  assert.equal(await agents.locator('input').isChecked(), false)
  assert.equal(await agents.locator('.agent-note').innerText(), '能查全部会议，文字会发给 agent 的服务商')
  step('the agents switch says where the text goes while it is off')
  await page.locator('.settings-dialog .drawer-x').click()

  // --- sound kept for one meeting alone, and the paused timer -----------------
  const sound = page.locator('.opt[data-option="sound"]')
  const keep = page.locator('.meeting-record-row input')
  await sound.click()
  assert.equal(await keep.isChecked(), false)
  await page.locator('.meeting-record-row .switch').click()
  assert.equal(await keep.isChecked(), true)
  await page.locator('.opt[data-option="lang"]').click()  // saving another setting does not undo it
  const saved = page.waitForResponse((r) => r.url().endsWith('/api/settings') && r.request().method() === 'POST')
  await page.locator('.opt-pop select').first().selectOption('en')
  await saved
  await page.waitForTimeout(500)
  await sound.click()
  assert.equal(await keep.isChecked(), true, 'another setting undid the choice for this meeting')
  assert.equal((await get('/settings')).record_audio, false, 'the button changed the setting')
  const asked = page.waitForRequest((r) => r.url().endsWith('/api/meeting/start'))
  await page.locator('.start-btn').click()
  assert.equal((await asked).postDataJSON().record, true)
  await page.locator('.live').waitFor()
  step('the sound button before a meeting is for that meeting, and leaves the setting alone')

  const timer = page.locator('.lh-timer')
  await until(() => timer.innerText(), (t) => t >= '00:00:02', 'the timer did not run')
  await page.locator('.live-bar .round[aria-label="暂停"]').click()
  await page.locator('.live-bar .round[aria-label="继续"]').waitFor()
  const stopped = await timer.innerText()
  await page.waitForTimeout(1500)
  await page.locator('.sidenav nav .navlink').first().click()
  await page.locator('.back-live').click()
  await page.locator('.live').waitFor()
  assert.equal(await timer.innerText(), stopped, 'the timer changed on leaving a paused meeting and coming back')
  step(`a paused meeting keeps its time (${stopped}) on leaving and coming back`)
  await page.locator('.live-bar .round[aria-label="继续"]').click()
  await until(() => timer.innerText(), (t) => t > stopped, 'the timer did not go on')

  await page.locator('.end-btn').click()
  await page.locator('.modal .m-btns button', { hasText: '结束会议' }).click()
  await until(() => get('/history'), (l) => l.length === 3 && l.every((m) => m.status === 'done'), 'the meeting was not saved')
  await page.locator('.start-btn').waitFor()
  await sound.click()
  assert.equal(await keep.isChecked(), false, 'the choice outlived its meeting')
  assert.equal((await get('/settings')).record_audio, false)
  step('after the meeting is saved the sound button is back at the setting')

  // --- the microphone turned off in Settings, with the start page open ----------
  const mic = page.locator('.opt-pop .pop-row:not(.meeting-record-row) input')
  assert.equal(await mic.isChecked(), true)
  await page.locator('.nav-foot .navlink').click()
  const off = page.waitForResponse((r) => r.url().endsWith('/api/settings') && r.request().method() === 'POST')
  await page.locator('.settings-dialog [data-setting="mic"] input').evaluate((el) => el.click())
  await off
  await page.mouse.click(5, 5)  // beside Settings: closes it
  await page.locator('.settings-dialog').waitFor({ state: 'detached' })
  await until(() => mic.isChecked(), (on) => !on, 'the start page still has the microphone on')
  const without = page.waitForRequest((r) => r.url().endsWith('/api/meeting/start'))
  await page.locator('.start-btn').click()
  assert.equal((await without).postDataJSON().mic, false)
  await page.locator('.live').waitFor()
  assert.equal((await get('/status')).mic, false, 'the meeting records the microphone')
  step('a microphone turned off in Settings is off on the open start page, and in the meeting')

  assert.deepEqual(errors, [])
  console.log('all passed')
} finally {
  await browser?.close()
  server.kill()
  rmSync(dir, { recursive: true, force: true })
}
