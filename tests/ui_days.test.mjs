// How History puts meetings into days. Run with `node --test tests/ui_days.test.mjs`
// (also run by test_ui_consent.py).
process.env.TZ = 'America/New_York'  // a zone with clock changes
import test from 'node:test'
import assert from 'node:assert/strict'
import { byDay, dayGroups, dayKey, dayOf, dayRange, listTitle, meetingDays, sortMeetings } from '../ui/src/days.js'

const at = (...parts) => new Date(...parts).getTime() / 1000
const meeting = (id, started_at, more = {}) => ({ id, started_at, duration: 60, utterances: 1, ...more })

test('a meeting belongs to the local day it began', () => {
  assert.equal(dayOf(at(2026, 11, 29, 0, 0)), '2026-12-29')
  assert.equal(dayOf(at(2026, 11, 29, 23, 59)), '2026-12-29')
  assert.deepEqual([...meetingDays([meeting(1, at(2026, 0, 5, 23, 30)), meeting(2, at(2026, 0, 5, 1, 0)), meeting(3, at(2026, 0, 6, 0, 10))])],
    ['2026-01-05', '2026-01-06'])
})

test('a day with a clock change is asked for whole', () => {
  for (const [key, hours] of [['2026-03-08', 23], ['2026-11-01', 25], ['2026-12-31', 24]]) {
    const [from, to] = dayRange(key)
    assert.equal((to - from) / 3600, hours, key)
    assert.equal(dayKey(new Date(from * 1000)), key)
    assert.equal(dayOf(to - 1), key)
    assert.notEqual(dayOf(to), key)
  }
})

test('within days a starred meeting keeps its place; the other orders put it first', () => {
  const list = [meeting(1, at(2026, 0, 5, 9), { duration: 10 }), meeting(2, at(2026, 0, 6, 9), { duration: 30 }),
                meeting(3, at(2026, 0, 4, 9), { starred: 1, duration: 20 })]
  const ids = (sort) => sortMeetings(list, sort).map((m) => m.id)
  assert.deepEqual(ids('newest'), [2, 1, 3])
  assert.deepEqual(ids('oldest'), [3, 1, 2])
  assert.deepEqual(ids('longest'), [3, 2, 1])
  assert.deepEqual(['newest', 'oldest', 'longest', 'utts', 'responds'].map(byDay), [true, true, false, false, false])
  assert.deepEqual(dayGroups(sortMeetings(list, 'newest')).map((g) => [g.day, g.meetings.map((m) => m.id)]),
    [['2026-01-06', [2]], ['2026-01-05', [1]], ['2026-01-04', [3]]])
})

test('the list leaves the time out of a title made of the time and the first words', () => {
  assert.equal(listTitle({ title: '2026-12-29 10:00 预算还没定…', title_by: 'auto' }), '预算还没定…')
  assert.equal(listTitle({ title: '2026-12-29 10:00 复盘', title_by: 'user' }), '2026-12-29 10:00 复盘')
  assert.equal(listTitle({ title: '会议 2026-12-29 10:00', title_by: '' }), '会议 2026-12-29 10:00')
})
