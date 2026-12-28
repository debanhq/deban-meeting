import { T } from '../i18n.js'
import { dateLocale, dayKey, meetingDays, tally } from '../days.js'
import { IcBack, IcNext, IcToday } from './Icons.jsx'

export const thisMonth = () => { const now = new Date(); return new Date(now.getFullYear(), now.getMonth(), 1) }

// A month with a dot under each day that has a meeting. `selected` is the one day
// chosen, or null; choosing it again, or the small icon, goes back to null, which shows
// as today, or as no day at all while a search is on. Everything, the month shown too
// (its first day), comes in as props, so any page can hold it.
export default function MonthCalendar({ lang, meetings, month: first, onMonth, selected, onSelect, searching }) {
  const locale = dateLocale(lang)
  const year = first.getFullYear()
  const month = first.getMonth()
  const weekStart = lang === 'zh' ? 1 : 0  // Monday in Chinese, Sunday elsewhere
  const blanks = (first.getDay() - weekStart + 7) % 7
  const length = new Date(year, month + 1, 0).getDate()
  const weeks = Math.ceil((blanks + length) / 7)
  const today = dayKey(new Date())
  const chosen = searching ? null : selected || today
  const sunday = new Date(2023, 0, 1)  // any Sunday, for the names of the days of the week
  const weekday = new Intl.DateTimeFormat(locale, { weekday: 'narrow' })
  const full = new Intl.DateTimeFormat(locale, { dateStyle: 'full' })
  const thisYear = year === new Date().getFullYear()
  const monthStyle = lang === 'en' ? 'long' : 'numeric'  // “12月”, not “十二月”
  const name = new Intl.DateTimeFormat(locale, { ...(thisYear ? {} : { year: 'numeric' }), month: monthStyle }).format(first)
  const days = meetingDays(meetings)
  const said = (label, [count, minutes]) => `${label} ${count}${T('mtgUnit')} · ${minutes}${T('minUnit')}`
  const prefix = dayKey(first).slice(0, 8)
  const turn = (by) => onMonth(new Date(year, month + by, 1))
  const away = selected !== null || prefix !== today.slice(0, 8)
  return (
    <div className="cal">
      <div className="cal-head">
        <button className="cal-turn" onClick={() => turn(-1)} title={T('calPrev')} aria-label={T('calPrev')}><IcBack size={16} /></button>
        <strong aria-live="polite" title={said(name, tally(meetings, (day) => day.startsWith(prefix)))}>{name}</strong>
        {away ? (
          <button className="cal-turn cal-today" onClick={() => { onMonth(thisMonth()); onSelect(null) }}
                  title={T('calToday')} aria-label={T('calToday')}><IcToday size={16} /></button>
        ) : null}
        <button className="cal-turn" onClick={() => turn(1)} title={T('calNext')} aria-label={T('calNext')}><IcNext size={16} /></button>
      </div>
      <div className="cal-grid">
        {Array.from({ length: 7 }, (_, i) => (
          <span className="cal-week" aria-hidden="true" key={'w' + i}>{weekday.format(new Date(sunday.getFullYear(), 0, sunday.getDate() + weekStart + i))}</span>
        ))}
        {Array.from({ length: weeks * 7 }, (_, i) => {
          const date = new Date(year, month, i - blanks + 1)
          const key = dayKey(date)
          if (date.getMonth() !== month) return <span className="cal-day out" aria-hidden="true" key={key}>{date.getDate()}</span>
          const has = days.has(key)
          const cls = 'cal-day' + (has ? ' has' : '') + (key === chosen ? ' on' : '') + (key === today ? ' today' : '')
          return (
            <button className={cls} key={key} data-day={key} aria-pressed={key === chosen}
                    title={key === today ? said(T('statToday'), tally(meetings, (day) => day === today)) : undefined}
                    aria-label={full.format(date) + (has ? ' •' : '')}
                    onClick={() => onSelect(key === selected ? null : key)}>{date.getDate()}</button>
          )
        })}
      </div>
    </div>
  )
}
