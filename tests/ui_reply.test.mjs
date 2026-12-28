// Renders the reply area of an alert card, which the Live card and History share.
// Needs the interface's packages (npm --prefix ui ci).
import test from 'node:test'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'

const ui = fileURLToPath(new URL('../ui/', import.meta.url))
const require = createRequire(ui + 'package.json')
const { build } = require('esbuild')

// The reading dictionary is a file address only Vite understands; nothing here loads it.
const addresses = {
  name: 'addresses',
  setup(b) {
    b.onResolve({ filter: /\?url/ }, (a) => ({ path: a.path, namespace: 'address' }))
    b.onLoad({ filter: /.*/, namespace: 'address' }, () => ({ contents: "export default ''" }))
  },
}

const bundle = (await build({
  plugins: [addresses],
  stdin: {
    contents: `
      import { createElement } from 'react'
      import { renderToStaticMarkup } from 'react-dom/server'
      import { StanceReply } from './components/InterventionCard.jsx'
      export const render = (iv) => renderToStaticMarkup(createElement(StanceReply, { iv, lang: 'src' }))
    `,
    resolveDir: ui + 'src', loader: 'js',
  },
  bundle: true, write: false, platform: 'node', format: 'cjs', jsx: 'automatic', loader: { '.css': 'empty' },
  logLevel: 'silent',
})).outputFiles[0].text

const nothing = () => {}
globalThis.window = { addEventListener: nothing, removeEventListener: nothing, dispatchEvent: nothing, location: { search: '', href: '' } }
globalThis.localStorage = { getItem: () => null, setItem: nothing, removeItem: nothing }
globalThis.document = { documentElement: {}, addEventListener: nothing }
const module = { exports: {} }
new Function('module', 'exports', 'require', bundle)(module, module.exports, require)
const { render } = module.exports

const now = () => Date.now() / 1000
const buttons = (html) => (html.match(/role="radio"/g) || []).length
const waiting = /class="reply-ex" style=/  // "still being made" or "could not be made"
const alert = (replies, extra = {}) => ({ iv_id: 1, stance: 'neutral', replies, created_at: now(), ...extra })
const main = { guide: 'MAINGUIDE', src: 'MAINREPLY' }
const others = { positive: { src: 'YES' }, negative: { src: 'NO' } }

test('an opinion or a request offers the three attitudes, while the others are on the way and after', () => {
  assert.equal(buttons(render(alert({ neutral: main }))), 3)
  assert.equal(buttons(render(alert({ neutral: main, ...others }))), 3)
})

test('a single reply has no attitude buttons and nothing still being made, live or in History', () => {
  const single = { neutral: { ...main, only: true } }
  // Live passes the replies as an object, History as the stored text; an old alert is long past waiting.
  for (const iv of [alert(single), alert(JSON.stringify(single), { id: 2, iv_id: undefined }),
    alert(single, { created_at: now() - 86400 })]) {
    const html = render(iv)
    assert.equal(buttons(html), 0)
    assert.doesNotMatch(html, waiting)
    assert.match(html, /MAINREPLY/)
    assert.match(html, /MAINGUIDE/)
    assert.doesNotMatch(html, /segctl/)
  }
})

test('a single reply whose attitude is not the neutral one is still shown', () => {
  const html = render(alert({ positive: { ...main, only: true } }, { stance: 'positive' }))
  assert.equal(buttons(html), 0)
  assert.match(html, /MAINREPLY/)
})

test('a request shows the fixed sentence first and offers accepting', () => {
  const held = { neutral: { guide: '', src: 'FIXEDLINE', fixed: true }, ...others }
  const html = render(alert(held))
  assert.equal(buttons(html), 3)
  assert.match(html, /FIXEDLINE/)
  assert.match(html, /aria-checked="true"[^>]*><span class="mk">△/)
})

test('with no sentence in the meeting language only the other attitudes are offered', () => {
  const blank = { neutral: { guide: '', src: '', fixed: true, blank: true }, ...others }
  for (const iv of [alert(blank), alert(JSON.stringify(blank), { id: 2, iv_id: undefined })]) {
    const html = render(iv)
    assert.equal(buttons(html), 2)
    assert.doesNotMatch(html, /△/)
    assert.match(html, /aria-checked="true"[^>]*><span class="mk">○/)
    assert.match(html, /YES/)
    assert.doesNotMatch(html, waiting)
  }
})

test('an alert stored before this was recorded keeps its attitudes', () => {
  const stored = alert(JSON.stringify({ neutral: main, ...others }), { created_at: now() - 86400 })
  assert.equal(buttons(render(stored)), 3)
  const incomplete = alert(JSON.stringify({ neutral: main }), { created_at: now() - 86400 })
  assert.equal(buttons(render(incomplete)), 3)
  assert.equal(buttons(render(alert(undefined, { reply_src: 'MAINREPLY', created_at: now() - 86400 }))), 3)
})
