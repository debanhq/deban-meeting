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
    ...(y === now.getFullYear() ? {} : { year: 'numeric' }), month: 'numeric', day: 'numeric', weekday: 'short',
  }).format(new Date(y, m - 1, d))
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

// A title of the time and the first words is shown in the list without the time,
// which the row already says.
export const listTitle = (m) => m.title_by === 'auto' ? String(m.title || '').replace(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2} /, '') : m.title
