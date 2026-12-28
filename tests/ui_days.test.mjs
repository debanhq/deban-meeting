// How the meetings page puts meetings into days. Run with `node --test tests/ui_days.test.mjs`
// (also run by test_ui_consent.py).
process.env.TZ = 'America/New_York'  // a zone with clock changes
import test from 'node:test'
import assert from 'node:assert/strict'
import { byDay, dayGroups, dayKey, dayLabel, dayOf, listTitle, onDay, shortDate, sortMeetings, tally } from '../ui/src/days.js'

const at = (...parts) => new Date(...parts).getTime() / 1000
const meeting = (id, started_at, more = {}) => ({ id, started_at, duration: 60, utterances: 1, ...more })

test('a meeting belongs to the local day it began', () => {
  assert.equal(dayOf(at(2026, 11, 29, 0, 0)), '2026-12-29')
  assert.equal(dayOf(at(2026, 11, 29, 23, 59)), '2026-12-29')
  const list = [meeting(1, at(2026, 0, 5, 23, 30)), meeting(2, at(2026, 0, 5, 1, 0)), meeting(3, at(2026, 0, 6, 0, 10))]
  assert.deepEqual(tally(list, (day) => day === '2026-01-05'), [2, 2])
  assert.deepEqual(tally(list, (day) => day.startsWith('2026-01')), [3, 3])
})

test('a chosen day lists that day alone', () => {
  const list = [meeting(1, at(2026, 0, 4, 9)), meeting(2, at(2026, 0, 5, 23, 59)), meeting(3, at(2026, 0, 6, 0, 0))]
  assert.deepEqual(onDay(list, null).map((m) => m.id), [1, 2, 3])
  assert.deepEqual(onDay(list, '2026-01-05').map((m) => m.id), [2])
})

test('a day is headed by its day alone, with the month when the calendar shows another', () => {
  const now = new Date(2026, 11, 29)
  assert.deepEqual(['zh', 'zh-Hant', 'ja', 'en'].map((lang) => dayLabel('2026-12-29', lang, '2026-12', now)),
    ['29日 周二', '29日 週二', '29日(火)', 'Tue 29'])
  assert.deepEqual(['zh', 'ja', 'en'].map((lang) => dayLabel('2026-11-30', lang, '2026-12', now)),
    ['11月30日 周一', '11月30日(月)', 'Mon, Nov 30'])
})

test('a day of another year is a whole date, the month with it even where the calendar shows it', () => {
  const now = new Date(2026, 11, 29)
  for (const shown of ['2025-12', '2026-12', null]) {
    assert.deepEqual(['zh', 'zh-Hant', 'ja', 'en'].map((lang) => dayLabel('2025-12-22', lang, shown, now)),
      ['2025年12月22日 周一', '2025年12月22日 週一', '2025年12月22日(月)', 'Mon, Dec 22, 2025'], String(shown))
  }
})

test('a row without a day heading says the year of an earlier one', () => {
  const now = new Date(2026, 11, 29)
  const langs = ['zh', 'zh-Hant', 'ja', 'en']
  assert.deepEqual(langs.map((lang) => shortDate(at(2025, 11, 22, 10), lang, now)), ['2025/12/22', '2025/12/22', '2025/12/22', '12/22/2025'])
  assert.deepEqual(langs.map((lang) => shortDate(at(2026, 11, 22, 10), lang, now)), ['12/22', '12/22', '12/22', '12/22'])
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

test('the list leaves the time out of a title that begins with it', () => {
  assert.equal(listTitle({ title: '2026-12-29 10:00 预算还没定…', title_by: 'auto' }), '预算还没定…')
  assert.equal(listTitle({ title: '2026-12-29 10:00 复盘', title_by: 'user' }), '2026-12-29 10:00 复盘')
  assert.equal(listTitle({ title: '会议 2026-12-29 10:00', title_by: '' }), '会议')
  assert.equal(listTitle({ title: 'Meeting 2026-12-29 10:00 (not closed properly)', title_by: '' }), 'Meeting (not closed properly)')
  assert.equal(listTitle({ title: '会議 2026-12-29 10:00（正常終了せず）', title_by: '' }), '会議（正常終了せず）')
  assert.equal(listTitle({ title: '会议 2026-12-29 10:00', title_by: 'user' }), '会议 2026-12-29 10:00')
  assert.equal(listTitle({ title: '周会', title_by: '' }), '周会')
  // Nobody named it: what it began with stands for the title, where anything was said.
  assert.equal(listTitle({ title: '会议 2026-12-24 11:00', title_by: '', opening: '年底盘点提前' }), '年底盘点提前')
  assert.equal(listTitle({ title: '会议 2026-12-24 11:00 (未正常结束)', title_by: '', opening: '年底盘点提前' }), '年底盘点提前 (未正常结束)')
  assert.equal(listTitle({ title: '周会', title_by: '', opening: '年底盘点提前' }), '周会')
})
