import { useState } from 'react'
import { T } from '../i18n.js'
import { dateLocale, dayKey } from '../days.js'

// A month with a dot under each day that has a meeting. Those days can be chosen;
// choosing the chosen one again goes back to all of them.
export default function MonthCalendar({ lang, days, selected, onSelect }) {
  const [first, setFirst] = useState(() => { const now = new Date(); return new Date(now.getFullYear(), now.getMonth(), 1) })
  const locale = dateLocale(lang)
  const year = first.getFullYear()
  const month = first.getMonth()
  const weekStart = lang === 'zh' ? 1 : 0  // Monday in Chinese, Sunday elsewhere
  const blanks = (first.getDay() - weekStart + 7) % 7
  const length = new Date(year, month + 1, 0).getDate()
  const today = dayKey(new Date())
  const sunday = new Date(2023, 0, 1)  // any Sunday, for the names of the days of the week
  const weekday = new Intl.DateTimeFormat(locale, { weekday: 'narrow' })
  const full = new Intl.DateTimeFormat(locale, { dateStyle: 'full' })
  const turn = (by) => setFirst(new Date(year, month + by, 1))
  return (
    <div className="cal">
      <div className="cal-head">
        <button onClick={() => turn(-1)} title={T('calPrev')} aria-label={T('calPrev')}>‹</button>
        <span aria-live="polite">{new Intl.DateTimeFormat(locale, { year: 'numeric', month: 'long' }).format(first)}</span>
        <button onClick={() => turn(1)} title={T('calNext')} aria-label={T('calNext')}>›</button>
      </div>
      <div className="cal-grid">
        {Array.from({ length: 7 }, (_, i) => (
          <span className="cal-week" aria-hidden="true" key={'w' + i}>{weekday.format(new Date(sunday.getFullYear(), 0, sunday.getDate() + weekStart + i))}</span>
        ))}
        {Array.from({ length: blanks }, (_, i) => <span key={'b' + i} />)}
        {Array.from({ length }, (_, i) => {
          const date = new Date(year, month, i + 1)
          const key = dayKey(date)
          const has = days.has(key)
          const cls = 'cal-day' + (has ? ' has' : '') + (key === selected ? ' on' : '') + (key === today ? ' today' : '')
          return has || key === selected ? (
            <button className={cls} key={key} data-day={key} aria-label={full.format(date)} aria-pressed={key === selected}
                    onClick={() => onSelect(key === selected ? null : key)}>{i + 1}</button>
          ) : <span className={cls} key={key}>{i + 1}</span>
        })}
      </div>
    </div>
  )
}
