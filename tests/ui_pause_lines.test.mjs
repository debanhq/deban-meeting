// A meeting's record shows where it was paused, so that the times do not just jump.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { meetingSeconds, withPauses } from '../ui/src/pauseLines.js'
import { STATUS_STRINGS } from '../ui/src/statusStrings.js'

const line = (uid, off) => ({ uid, off })
const pause = (at, from = 100, to = 160) => ({ at, from, to })
const order = (rows) => rows.map((r) => (r.pause ? `pause@${r.pause.at}` : r.line.uid))

test('a pause stands after what was said before it and before what came after', () => {
  const lines = [line(1, 2), line(2, 9.5), line(3, 10), line(4, 30)]
  assert.deepEqual(order(withPauses(lines, [pause(10)])), [1, 2, 3, 'pause@10', 4])
  assert.deepEqual(order(withPauses(lines, [pause(0), pause(20), pause(25), pause(99)])),
    ['pause@0', 1, 2, 3, 'pause@20', 'pause@25', 4, 'pause@99'])
  assert.deepEqual(order(withPauses([], [pause(5)])), ['pause@5'])
  assert.deepEqual(order(withPauses(lines, undefined)), [1, 2, 3, 4])
  // One still waiting to be placed goes where it is.
  assert.deepEqual(order(withPauses([line(1, 2), { uid: -1 }], [pause(10)])), [1, -1, 'pause@10'])
})

test('it says from when to when, or from when alone', () => {
  const said = {
    zh: ['暂停 18:40–18:41', '从 18:40 起暂停'],
    'zh-Hant': ['暫停 18:40–18:41', '從 18:40 起暫停'],
    ja: ['一時停止 18:40–18:41', '18:40 から一時停止'],
    en: ['Paused 18:40–18:41', 'Paused from 18:40'],
  }
  for (const [language, [both, from]] of Object.entries(said)) {
    assert.equal(STATUS_STRINGS[language].pauseSpan('18:40', '18:41'), both, language)
    assert.equal(STATUS_STRINGS[language].pauseFrom('18:40'), from, language)
  }
})

test('both places that show a meeting give the record its pauses', () => {
  const source = (name) => readFileSync(new URL(`../ui/src/${name}`, import.meta.url), 'utf8')
  assert.match(source('views/History.jsx'), /pauses=\{filter\.trim\(\) \? \[\] : pauses\}/)
  assert.match(source('views/Live.jsx'), /<Transcript utterances=\{utts\} pauses=\{pauses\}/)
  assert.match(source('App.jsx'), /if \('pauses' in ev\) setPauses\(ev\.pauses \|\| \[\]\)/)
})

test('a paused meeting has run up to where the pause began, whenever its page is opened', () => {
  const pauses = [{ at: 12, from: 112, to: 160 }, { at: 50.4, from: 198.4, to: null }]
  assert.equal(meetingSeconds('paused', 148, pauses, 900), 50.4)
  assert.equal(meetingSeconds('recording', 148, [pauses[0]], 200), 52)
  // Not known yet: the page keeps what it had.
  assert.equal(meetingSeconds('paused', 148, [], 900), null)
  assert.equal(meetingSeconds('recording', null, [], 900), null)
  assert.equal(meetingSeconds('idle', 148, pauses, 900), null)
})
