// What the card that lets a plugin in says of it, in each of the two copies of Deban.
// Only the copy the plugin downloaded lets a connection read earlier meetings of its own.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { CONNECTOR_STRINGS } from '../ui/src/connectorStrings.js'

const said = {
  zh: {
    usually: '平时，每次开始都有通知，录音时菜单栏会有标记；',
    both: '能改“默认保存录音”这个设置',
    desktop: '它拿不到录音，也看不到别的会议',
    own: '以前由 Orca 插件开始的会议，它也能读到同样这些内容；别的会议看不到。它拿不到录音。',
  },
  'zh-Hant': {
    usually: '平時，每次開始都有通知，錄音時選單列會有標記；',
    both: '能更改「默認保存錄音」這個設定',
    desktop: '它拿不到錄音，也看不到其他會議',
    own: '以前由 Orca 外掛程式開始的會議，它也能讀到同樣這些內容；其他會議看不到。它拿不到錄音。',
  },
  ja: {
    usually: '通常は、開始のたびに通知があり、',
    both: '「録音のデフォルト設定」を変更できます',
    desktop: '録音やほかの会議にはアクセスできません',
    own: 'これまでに Orca プラグインから始めた会議についても、同じ内容を読み取れます。ほかの会議は読み取れません。録音にはアクセスできません。',
  },
  en: {
    usually: 'Normally, you get a notification at every start and a mark is in the menu bar while it records. You can disconnect it in Settings at any time.',
    both: 'can change the “Record by default” setting',
    desktop: 'It can’t get recordings or other meetings.',
    own: 'It can also read the same details of earlier meetings started from the Orca plugin, but not of any other meetings. It can’t get recordings.',
  },
}

test('each copy says what is true of it', () => {
  for (const [language, words] of Object.entries(said)) {
    const { conPairAllows: desktop, conPairAllowsOwn: own } = CONNECTOR_STRINGS[language]
    for (const card of [desktop, own]) {
      assert.ok(card.includes(words.usually), `${language} usually`)
      assert.ok(card.includes(words.both), `${language} setting`)
    }
    assert.ok(desktop.includes(words.desktop) && !desktop.includes(words.own), `${language} desktop`)
    assert.ok(own.includes(words.own) && !own.includes(words.desktop), `${language} own`)
  }
  const host = readFileSync(new URL('../ui/src/components/ConnectorHost.jsx', import.meta.url), 'utf8')
  assert.match(host, /const allows = CT\(data\.own \? 'conPairAllowsOwn' : 'conPairAllows'\)/)
})
