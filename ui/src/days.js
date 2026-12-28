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

const LOCALES = { zh: 'zh-CN', 'zh-Hant': 'zh-TW', ja: 'ja-JP', en: 'en-US' }
export const dateLocale = (lang) => LOCALES[lang] || 'en-US'

// The heading of a day: the day of the month and of the week. The month comes with it
// only when it is not `month` (YYYY-MM, the one the calendar shows), and the year only
// when it is not this one, and then the month with it: a year and a day alone is no date.
export function dayLabel(key, lang, month = null, now = new Date()) {
  const [y, m, d] = key.split('-').map(Number)
  const date = new Date(y, m - 1, d)
  const locale = dateLocale(lang)
  const bare = month === key.slice(0, 7) && y === now.getFullYear()
  if (lang === 'zh' || lang === 'zh-Hant') {
    const week = new Intl.DateTimeFormat(locale, { weekday: 'short' }).format(date)
    return `${y === now.getFullYear() ? '' : `${y}年`}${bare ? '' : `${m}月`}${d}日 ${week}`
  }
  if (lang === 'en' && bare) return `${new Intl.DateTimeFormat(locale, { weekday: 'short' }).format(date)} ${d}`
  return new Intl.DateTimeFormat(locale, {
    ...(bare ? {} : { month: 'short', ...(y === now.getFullYear() ? {} : { year: 'numeric' }) }), day: 'numeric', weekday: 'short',
  }).format(date)
}

// The date on a row that no day heading stands over: the month and day, and the year
// when it is not this one.
export function shortDate(seconds, lang, now = new Date()) {
  const date = new Date(seconds * 1000)
  return new Intl.DateTimeFormat(dateLocale(lang), {
    ...(date.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }), month: 'numeric', day: 'numeric',
  }).format(date)
}

// A chosen day lists that day alone; with none chosen it is today, and everything
// from today back.
export const onDay = (meetings, day) => day ? meetings.filter((m) => dayOf(m.started_at) === day) : meetings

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
// without it: the row and its day already say when. A meeting nobody has named is
// shown by what it began with (`opening`), where anything was said.
const DEFAULT_TITLE = /^(会议|會議|会議|Meeting) \d{4}-\d{2}-\d{2} \d{2}:\d{2}(?= |（|$)/
// Only the time: nobody has named it.
export const isDefaultTitle = (title) => !title || DEFAULT_TITLE.test(title)

export function listTitle(m) {
  const title = String(m.title || '')
  if (m.title_by === 'auto') return title.replace(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2} /, '')
  if (m.title_by) return title
  const unnamed = !title || DEFAULT_TITLE.test(title)
  if (unnamed && m.opening) return m.opening + title.replace(DEFAULT_TITLE, '')
  return title.replace(DEFAULT_TITLE, '$1')
}
