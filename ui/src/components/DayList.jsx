import { Fragment } from 'react'
import { T } from '../i18n.js'
import { IcWave } from './Icons.jsx'
import { byDay, dayGroups, dayLabel, listTitle, sortMeetings } from '../days.js'

export function fmtDur(sec) {
  const m = Math.round((sec || 0) / 60)
  if (!m) return '<1' + T('minUnit')
  return m >= 60 ? `${Math.floor(m / 60)}h${String(m % 60).padStart(2, '0')}` : `${m}${T('minUnit')}`
}

// The heading of a day. With `onClear`, the one chosen day, with the way back to all.
export function DayHead({ day, lang, onClear }) {
  return (
    <div className="hist-day">
      <span>{dayLabel(day, lang)}</span>
      {onClear ? <button onClick={onClear} title={T('calAll')} aria-label={T('calAll')}>✕</button> : null}
    </div>
  )
}

function Row({ m, on, timeOnly, onOpen, onStar, onRename, onDelete }) {
  const started = new Date(m.started_at * 1000)
  return (
    <div className={'hist-item' + (on ? ' on' : '')} onClick={() => onOpen(m.id)}>
      <div className="t" title={[...(m.me ? [m.me.name || T('me')] : []), ...(m.participants || [])].join('、')}>
        {m.starred ? <span className="fav">★ </span> : null}{listTitle(m) || `#${m.id}`}
        {m.status === 'live' ? <span className="arch-badge">{T('archBadge')}</span> : null}
        {(m.missing_audio || '').split(',').filter(Boolean).map((part) => <span className="arch-badge" data-missing={part} key={part}>{T(`missing_${part}`)}</span>)}
      </div>
      {m.opening ? <div className="opening">{m.opening}</div> : null}
      <div className="s">
        {timeOnly ? started.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : started.toLocaleString()}
        {m.duration ? ` · ${fmtDur(m.duration)}` : ''} · {m.utterances}{T('utt')}
        {m.has_audio ? <span className="s-mic"><IcWave size={11} /></span> : null}
        {m.responds ? ` · 🔴${m.responds}` : ''}
      </div>
      <div className="acts">
        {onStar ? <span className={m.starred ? 'star-on' : ''} title={m.starred ? T('unstar') : T('star')}
                        onClick={(e) => { e.stopPropagation(); onStar(m) }}>{m.starred ? '★' : '☆'}</span> : null}
        {onRename ? <span title={T('rename')} onClick={(e) => { e.stopPropagation(); onRename(m) }}>✎</span> : null}
        {onDelete && m.status !== 'live' ? <span title={T('del')} onClick={(e) => { e.stopPropagation(); onDelete(m) }}>✕</span> : null}
      </div>
    </div>
  )
}

// Meetings as /api/history lists them, in one of its orders, day by day in the two by
// time. With `day` (a key from days.js), only that day's. Everything it shows and does
// comes in as props, so any page can hold it.
export default function DayList({ meetings, sort = 'newest', day = null, lang, selectedId, onOpen, onClearDay, onStar, onRename, onDelete }) {
  const sorted = sortMeetings(meetings, sort)
  const rows = (list) => list.map((m) => (
    <Row key={m.id} m={m} on={selectedId === m.id} timeOnly={Boolean(day) || byDay(sort)}
         onOpen={onOpen} onStar={onStar} onRename={onRename} onDelete={onDelete} />
  ))
  if (day) return <><DayHead day={day} lang={lang} onClear={onClearDay} />{rows(dayGroups(sorted).find((g) => g.day === day)?.meetings || [])}</>
  if (!byDay(sort)) return <>{rows(sorted)}</>
  return <>{dayGroups(sorted).map((g) => <Fragment key={g.day}><DayHead day={g.day} lang={lang} />{rows(g.meetings)}</Fragment>)}</>
}
