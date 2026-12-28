// The card that lets agents look up meetings: its words in four languages.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { AGENTS, AGENT_STRINGS, agentText } from '../ui/src/agentStrings.js'

test('every language has every sentence, and names the agent it copies for', () => {
  assert.deepEqual(Object.keys(AGENT_STRINGS).sort(), ['en', 'ja', 'zh', 'zh-Hant'])
  for (const [language, words] of Object.entries(AGENT_STRINGS)) {
    assert.deepEqual(Object.keys(words), Object.keys(AGENT_STRINGS.en), language)
    for (const [key, text] of Object.entries(words)) assert.ok(text.trim(), `${language} ${key}`)
    assert.ok(words.copy.includes('{name}'), language)
  }
  assert.equal(agentText('fr'), AGENT_STRINGS.en)
  assert.deepEqual(AGENTS.map(([key]) => key), ['claude', 'codex', 'orca'])
})

test('Traditional Chinese says its own words', () => {
  assert.equal(AGENT_STRINGS['zh-Hant'].on, '能查全部會議，文字會傳送給 agent 的服務供應商')
  assert.ok(!AGENT_STRINGS['zh-Hant'].move.includes('文件夹'))
})

test('the card is on the settings page, under the connected apps', () => {
  const settings = readFileSync(new URL('../ui/src/views/Settings.jsx', import.meta.url), 'utf8')
  assert.match(settings, /<ConnectedApps \/>\s*<AgentAccess \/>/)
})
