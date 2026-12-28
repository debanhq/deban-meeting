import { Fragment } from 'react'
import { isImeKey } from '../keyboard.js'
import { T } from '../i18n.js'
import { IcEdit, IcWave, IcX } from './Icons.jsx'
import { byDay, dateLocale, dayGroups, dayLabel, listTitle, onDay, sortMeetings } from '../days.js'

export function fmtDur(sec) {
  const m = Math.round((sec || 0) / 60)
  if (!m) return '<1' + T('minUnit')
  return m >= 60 ? `${Math.floor(m / 60)}h${String(m % 60).padStart(2, '0')}` : `${m}${T('minUnit')}`
}

export function clockOf(seconds, lang) {
  return new Date(seconds * 1000).toLocaleTimeString(dateLocale(lang), { hour: '2-digit', minute: '2-digit', hour12: false })
}

// One meeting's row: when, what it was and with whom, how long. Also what a search
// answers with (`sub` is then the words found).
export function Row({ m, id = m.id, when, sub, on, onOpen, children }) {
  return (
    <div className={'hist-item' + (on ? ' on' : '')} role="button" tabIndex={0} onClick={() => onOpen(id)}
         onKeyDown={(e) => { if (e.target === e.currentTarget && !isImeKey(e) && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); onOpen(id) } }}>
      <time>{when}</time>
      <div className="mid">
        <div className="t">
          {m.starred ? <span className="fav">★ </span> : null}{listTitle(m) || `#${id}`}
          {m.status === 'live' ? <span className="arch-badge">{T('archBadge')}</span> : null}
          {(m.missing_audio || '').split(',').filter(Boolean).map((part) => <span className="arch-badge" data-missing={part} key={part}>{T(`missing_${part}`)}</span>)}
        </div>
        {sub}
      </div>
      {children}
    </div>
  )
}

function MeetingRow({ m, when, on, onOpen, onStar, onRename, onDelete }) {
  const people = [...(m.me ? [m.me.name || T('me')] : []), ...(m.participants || [])].join('、')
  const action = (name, icon, run, cls) => (
    <button className={cls} title={T(name)} aria-label={T(name)} onClick={(e) => { e.stopPropagation(); run(m) }}>{icon}</button>
  )
  return (
    <Row m={m} when={when} on={on} onOpen={onOpen} sub={m.participants?.length ? <div className="s">{m.participants.join('、')}</div> : null}>
      <em title={[`${m.utterances}${T('utt')}`, people].filter(Boolean).join(' · ')}>
        {m.responds ? <span className="responds">🔴{m.responds}</span> : null}
        {m.has_audio ? <span className="s-mic"><IcWave size={11} /></span> : null}
        {m.duration ? fmtDur(m.duration) : ''}
      </em>
      <div className="acts">
        {onStar ? action(m.starred ? 'unstar' : 'star', m.starred ? '★' : '☆', onStar, m.starred ? 'star-on' : '') : null}
        {onRename ? action('rename', <IcEdit size={13} />, onRename) : null}
        {onDelete && m.status !== 'live' ? action('del', <IcX size={13} />, onDelete) : null}
      </div>
    </Row>
  )
}

export function DayHead({ day, lang, month }) {
  return <div className="hist-day">{dayLabel(day, lang, month)}</div>
}

// Meetings as /api/history lists them, in one of its orders, day by day in the two by
// time; with `day` (a key from days.js), that day's alone. `month` is the one the
// calendar shows. Everything it shows and does comes in as props, so any page can hold it.
export default function DayList({ meetings, sort = 'newest', day = null, month = null, lang, selectedId, onOpen, onStar, onRename, onDelete }) {
  const sorted = sortMeetings(onDay(meetings, day), sort)
  // A chosen day with nothing in it still says which it is.
  if (day && !sorted.length) return <DayHead day={day} lang={lang} month={month} />
  const row = (m, when) => <MeetingRow key={m.id} m={m} when={when} on={selectedId === m.id} onOpen={onOpen}
                                       onStar={onStar} onRename={onRename} onDelete={onDelete} />
  if (!byDay(sort)) {
    const date = new Intl.DateTimeFormat(dateLocale(lang), { month: 'numeric', day: 'numeric' })
    return <>{sorted.map((m) => row(m, `${date.format(new Date(m.started_at * 1000))} ${clockOf(m.started_at, lang)}`))}</>
  }
  return <>{dayGroups(sorted).map((g) => (
    <Fragment key={g.day}><DayHead day={g.day} lang={lang} month={month} />{g.meetings.map((m) => row(m, clockOf(m.started_at, lang)))}</Fragment>
  ))}</>
}
