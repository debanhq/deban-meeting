// What the window asks before deleting says where the thing goes: Recently deleted,
// for 30 days, or gone for good. Run with `node --test tests/ui_delete_words.test.mjs`
// (also run by test_ui_consent.py). Needs the interface's packages (npm --prefix ui ci).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const stored = new Map()
globalThis.localStorage = { getItem: (k) => stored.get(k) ?? null, setItem: (k, v) => stored.set(k, String(v)) }
globalThis.fetch = async () => ({ status: 200 })
const { T, setUiLang } = await import('../ui/src/i18n.js')

const GONE = /不可恢复|不可恢復|不可復原|無法復原|元に戻せません|Cannot be undone/
const BACK = { zh: /移到最近删除？30 天内可恢复。$/, 'zh-Hant': /移到最近刪除？30 天內可恢復。$/,
  ja: /「最近削除した項目」に移動しますか？30日間は復元できます。$/, en: /to Recently Deleted\? You can restore (it|them) for 30 days\.$/ }

test('30 days is what Recently deleted keeps', () => {
  assert.match(readFileSync(new URL('../app/trash.py', import.meta.url), 'utf8'), /^RETENTION_DAYS = 30$/m)
})

for (const [language, back] of Object.entries(BACK)) {
  test(`${language}: deleting says what can be undone`, async () => {
    setUiLang(language)
    // The Traditional Chinese converter is loaded when first chosen.
    for (let i = 0; language === 'zh-Hant' && i < 200 && T('trash') !== '最近刪除'; i++) await new Promise((r) => setTimeout(r, 10))
    for (const key of ['delConfirm', 'personDelConfirm', 'personDelVoiceConfirm', 'ctxDelConfirm']) {
      const said = T(key, 'Sato')
      assert.match(said, back, key)
      assert.doesNotMatch(said, GONE, key)
    }
    // These are deleted outright.
    for (const said of [T('uttDelConfirm', 'x'), T('spkDelUttsConfirm', 'Sato', 2), T('trashPurgeConfirm', 'x'), T('trashPurgeAllConfirm', 2)]) {
      assert.match(said, GONE)
    }
  })
}
