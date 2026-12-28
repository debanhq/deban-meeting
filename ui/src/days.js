// A meeting belongs to the day it began, in this computer's time zone.
export function dayKey(date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
}

export const dayOf = (seconds) => dayKey(new Date(seconds * 1000))

// The days that have a meeting, for the calendar's dots.
export const meetingDays = (meetings) => new Set(meetings.map((m) => dayOf(m.started_at)))

// [{ day, meetings }], in the order the meetings come in.
export function dayGroups(meetings) {
  const groups = new Map()
  for (const m of meetings) {
    const day = dayOf(m.started_at)
    if (!groups.has(day)) groups.set(day, { day, meetings: [] })
    groups.get(day).meetings.push(m)
  }
  return [...groups.values()]
}

// [from, to) of a day in epoch seconds. Built from the next date, not by adding
// 24 hours: a day with a clock change is shorter or longer.
export function dayRange(key) {
  const [y, m, d] = key.split('-').map(Number)
  return [new Date(y, m - 1, d).getTime() / 1000, new Date(y, m - 1, d + 1).getTime() / 1000]
}

const LOCALES = { zh: 'zh-CN', 'zh-Hant': 'zh-TW', ja: 'ja-JP', en: 'en-US' }
export const dateLocale = (lang) => LOCALES[lang] || 'en-US'

export function dayLabel(key, lang, now = new Date()) {
  const [y, m, d] = key.split('-').map(Number)
  return new Intl.DateTimeFormat(dateLocale(lang), {
    ...(y === now.getFullYear() ? {} : { year: 'numeric' }), month: 'short', day: 'numeric', weekday: 'short',
  }).format(new Date(y, m - 1, d))
}

// The list starts at the chosen day and goes on: back in time, or forward when the
// oldest come first. With no day chosen it is today, and everything.
export function fromDay(meetings, day, sort) {
  if (!day) return meetings
  return meetings.filter((m) => sort === 'oldest' ? dayOf(m.started_at) >= day : dayOf(m.started_at) <= day)
}

// The same, as the range a search is confined to: [from, to), either end open.
export function searchRange(day, sort) {
  if (!day) return [null, null]
  const [from, to] = dayRange(day)
  return sort === 'oldest' ? [from, null] : [null, to]
}

// How many meetings, and their minutes, among those `match` takes.
export function tally(meetings, match) {
  const taken = meetings.filter((m) => match(dayOf(m.started_at)))
  return [taken.length, Math.round(taken.reduce((sum, m) => sum + (m.duration || 0), 0) / 60)]
}

// Newest and oldest are read day by day; the other orders are one list. Starred
// meetings come first only there: within days, a meeting stays in its own.
export const byDay = (sort) => sort === 'newest' || sort === 'oldest'

export function sortMeetings(list, sort) {
  return [...list].sort((a, b) => {
    if (!byDay(sort) && (b.starred || 0) !== (a.starred || 0)) return (b.starred || 0) - (a.starred || 0)
    if (sort === 'oldest') return a.started_at - b.started_at
    if (sort === 'longest') return (b.duration || 0) - (a.duration || 0)
    if (sort === 'utts') return (b.utterances || 0) - (a.utterances || 0)
    if (sort === 'responds') return (b.responds || 0) - (a.responds || 0)
    return b.started_at - a.started_at
  })
}

// A title that starts with the time, or is only the time, is shown in the list
// without it: the row and its day already say when.
const DEFAULT_TITLE = /^(会议|會議|会議|Meeting) \d{4}-\d{2}-\d{2} \d{2}:\d{2}(?= |（|$)/
export function listTitle(m) {
  const title = String(m.title || '')
  if (m.title_by === 'auto') return title.replace(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2} /, '')
  return m.title_by ? title : title.replace(DEFAULT_TITLE, '$1')
}
