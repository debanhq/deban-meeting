import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { CAPTURE_STRINGS } from '../ui/src/captureStrings.js'

test('a speaker model that is not used is said in the window, with the way to get it again', () => {
  for (const lang of ['zh', 'zh-Hant', 'ja', 'en']) assert.ok(CAPTURE_STRINGS[lang].voiceModelAltered, lang)
  const app = readFileSync(new URL('../ui/src/App.jsx', import.meta.url), 'utf8')
  assert.match(app, /'voice_model_altered' in ev/)
  assert.match(app, /data-notice="voice-model-altered">\{T\('voiceModelAltered'\)\}\s*\{' '\}<button onClick=\{\(\) => post\('\/models\/prepare'/)
})
