// In the copy of Deban the plugin downloaded, the window speaks the language of the
// plugin's panel, and that is never written down as the person's own choice.
import test from 'node:test'
import assert from 'node:assert/strict'

const stored = new Map([['mc_ui', 'ja']])
const written = []   // every ui_lang sent to the service
const spoken = []    // every window_lang: what the window speaks, which is nobody's choice
globalThis.localStorage = { getItem: (k) => stored.get(k) ?? null, setItem: (k, v) => stored.set(k, String(v)) }
globalThis.fetch = async (url, opts) => {
  if (url === '/api/settings') {
    const body = JSON.parse(opts.body)
    if ('ui_lang' in body) written.push(body.ui_lang)
    if ('window_lang' in body) spoken.push(body.window_lang)
  }
  return { status: 200 }
}
const fresh = (n) => import(`../ui/src/i18n.js?${n}`)
const settle = () => new Promise((resolve) => setTimeout(resolve, 10))

test('the panel\'s language is shown and not written down', async () => {
  written.length = 0
  const i18n = await fresh(1)
  let told = []
  i18n.onLangChange((l) => told.push(l))
  await settle()
  assert.deepEqual(written, [])          // not before the service has said whose language holds
  i18n.setPanelLang('zh')
  await settle()
  assert.equal(i18n.getUiLang(), 'zh')
  assert.equal(i18n.T('paused'), '已暂停')
  assert.equal(stored.get('mc_ui'), 'ja')
  assert.deepEqual(written, [])
  assert.deepEqual(told, ['zh'])
  i18n.setPanelLang('')                  // no longer the plugin's copy's to say
  await settle()
  assert.equal(i18n.getUiLang(), 'ja')
  assert.deepEqual(written, [])
})

test('the choice the service keeps is shown, and nothing is written over it', async () => {
  // The desktop app's port changes at every start, so the page has kept nothing.
  written.length = 0
  spoken.length = 0
  stored.delete('mc_ui')
  const i18n = await fresh(2)
  const told = []
  i18n.onLangChange((l) => told.push(l))
  i18n.setPanelLang('', 'ja')            // the first word of a connection
  i18n.setPanelLang('')                  // and the words after it
  i18n.setPanelLang(undefined)
  await settle()
  assert.equal(i18n.getUiLang(), 'ja')
  assert.deepEqual(told, ['ja'])
  assert.deepEqual(written, [])
  assert.deepEqual(spoken, [])
  i18n.setUiLang('en')                   // chosen by the person
  await settle()
  assert.deepEqual(written, ['en'])
  stored.set('mc_ui', 'ja')
})

test('where nothing was chosen, the service is told what the window speaks, not as a choice', async () => {
  written.length = 0
  spoken.length = 0
  const i18n = await fresh(6)
  i18n.setPanelLang('', '')
  await settle()
  assert.deepEqual(written, [])
  assert.deepEqual(spoken, ['ja'])
})

test('a message about the meeting under way leaves the panel\'s language alone', async () => {
  written.length = 0
  spoken.length = 0
  stored.set('mc_ui', 'ja')
  const i18n = await fresh(7)
  // The first word of a connection, then what is said while a meeting goes on: none of the
  // latter are kept for later, so each comes with id -1 and nothing of the panel's language.
  i18n.hearPanelLang({ type: 'state', id: -1, plugin_lang: 'zh', ui_lang: '' })
  for (const word of [{ sys_heard: true }, { mic_problem: null }, { mic_problem: 'mic_lost' }, { sound_notice: null }]) {
    i18n.hearPanelLang({ type: 'state', id: -1, ...word })
    assert.equal(i18n.getUiLang(), 'zh', JSON.stringify(word))
    assert.equal(i18n.getPanelLang(), 'zh', JSON.stringify(word))
  }
  i18n.hearPanelLang({ type: 'state', id: -1, plugin_lang: '' })   // the service says it no longer holds
  assert.equal(i18n.getPanelLang(), '')
  assert.equal(i18n.getUiLang(), 'ja')
  await settle()
  assert.deepEqual(written, [])
  const { readFileSync } = await import('node:fs')
  const app = readFileSync(new URL('../ui/src/App.jsx', import.meta.url), 'utf8')
  assert.match(app, /hearPanelLang\(ev\)/)
  assert.doesNotMatch(app, /setPanelLang/)
})

test('the setting that would do nothing is shut and says why', async () => {
  const { readFileSync } = await import('node:fs')
  const settings = readFileSync(new URL('../ui/src/views/Settings.jsx', import.meta.url), 'utf8')
  assert.match(settings, /<select id="ui-language" value=\{getUiLang\(\)\} disabled=\{!!getPanelLang\(\)\}/)
  assert.match(settings, /getPanelLang\(\) && <div className="hint">\{T\('uiLangFollowsPanel'\)\}/)
  const i18n = await fresh(3)
  assert.equal(i18n.getPanelLang(), '')
  i18n.setPanelLang('en')
  assert.equal(i18n.getPanelLang(), 'en')
  assert.equal(i18n.T('uiLangFollowsPanel'), 'Language follows the panel in Orca.')
})

test('a panel in Traditional Chinese is shown in it, what is not written out too', async () => {
  const i18n = await fresh(5)
  const told = []
  i18n.onLangChange((l) => told.push(l))
  i18n.setPanelLang('zh-Hant')
  assert.equal(i18n.getUiLang(), 'zh-Hant')
  for (let n = 0; n < 300 && i18n.T('paused') !== '已暫停'; n++) await settle()
  assert.equal(i18n.T('paused'), '已暫停')
  assert.equal(told.at(-1), 'zh-Hant')
})

test('a paused meeting is said in the settled words', async () => {
  const i18n = await fresh(4)
  const said = {
    zh: ['已暂停，不会记录。', '麦克风仍连着，系统标记会亮着。'],
    'zh-Hant': ['已暫停，不會記錄。', '麥克風仍連著，系統標記會亮著。'],
    ja: ['一時停止中です。この間は記録されません。', 'マイクは接続されたままのため、システムの表示は点いたままになります。'],
    en: ['Paused. Nothing is being recorded.', ' The microphone stays connected, so the system’s indicator stays on.'],
  }
  for (const [language, [first, second]] of Object.entries(said)) {
    i18n.setUiLang(language)
    assert.equal(i18n.T('pausedNote'), first, language)
    assert.equal(i18n.T('pausedNoteMic'), second, language)
  }
  const { readFileSync } = await import('node:fs')
  const app = readFileSync(new URL('../ui/src/App.jsx', import.meta.url), 'utf8')
  assert.match(app, /const micKept = micOn && !sound\.microphone && !micProblem && !micLost/)
  assert.match(app, /\{T\('pausedNote'\)\}\{micKept && T\('pausedNoteMic'\)\}/)
})
