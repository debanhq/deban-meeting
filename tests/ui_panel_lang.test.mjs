// In the copy of Deban the plugin downloaded, the window speaks the language of the
// plugin's panel, and that is never written down as the person's own choice.
import test from 'node:test'
import assert from 'node:assert/strict'

const stored = new Map([['mc_ui', 'ja']])
const written = []   // every ui_lang sent to the service
globalThis.localStorage = { getItem: (k) => stored.get(k) ?? null, setItem: (k, v) => stored.set(k, String(v)) }
globalThis.fetch = async (url, opts) => {
  if (url === '/api/settings') written.push(JSON.parse(opts.body).ui_lang)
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
  assert.deepEqual(written, ['ja'])
})

test('without a panel the person\'s language is told to the service once', async () => {
  written.length = 0
  const i18n = await fresh(2)
  i18n.setPanelLang('')
  i18n.setPanelLang(undefined)
  await settle()
  assert.equal(i18n.getUiLang(), 'ja')
  assert.deepEqual(written, ['ja'])
  i18n.setUiLang('en')
  await settle()
  assert.deepEqual(written, ['ja', 'en'])
})
