import { useEffect, useState } from 'react'
import { T, getUiLang } from '../i18n.js'
import { api, post, del } from '../api.js'
import { modal } from '../components/Modal.jsx'
import MonthCalendar from '../components/MonthCalendar.jsx'
import DayList, { Row, clockOf } from '../components/DayList.jsx'
import StartPanel from '../components/StartPanel.jsx'
import PillSelect from '../components/PillSelect.jsx'
import { IcSearch, IcSort } from '../components/Icons.jsx'
import { dateLocale, fromDay, searchRange } from '../days.js'
import History from './History.jsx'

// The page the window opens on: the calendar and the record button beside the meetings,
// day by day. A meeting chosen there takes the whole page until the way back.
export default function Meetings({ mode, paused, histTick, openId, onOpened, homeTick, ctl, onShowLive, status, navButton,
                                   llmOn, llmError, llmLocal, aiPending, onRenamed, openIv, onOpenedIv, summarizing }) {
  const [list, setList] = useState([])
  const [loaded, setLoaded] = useState(null)  // "no meetings" only once that is known; false: unreadable
  const [sel, setSel] = useState(null)
  const [q, setQ] = useState('')
  const [hits, setHits] = useState(null)
  const [sort, setSort] = useState('newest')
  const [day, setDay] = useState(null)  // the day the list starts at; null: today
  const [calendar, setCalendar] = useState(0)  // a new one shows this month again
  const lang = getUiLang()

  const reload = () => {
    api('/history').then((l) => { if (l) setList(l); setLoaded((was) => Boolean(l) || was === true) })
  }
  useEffect(() => { reload() }, [histTick, mode])
  useEffect(() => { if (openId) { setSel(openId); onOpened && onOpened() } }, [openId])
  useEffect(() => { setSel(null) }, [homeTick])

  useEffect(() => {
    if (!q.trim()) { setHits(null); return }
    let current = true  // an answer for another day or other words is dropped
    const [from, to] = searchRange(day, sort)
    const within = (from === null ? '' : `&from=${from}`) + (to === null ? '' : `&to=${to}`)
    const t = setTimeout(() => api(`/search?q=${encodeURIComponent(q)}${within}`).then((r) => { if (current) setHits(r) }), 300)
    return () => { current = false; clearTimeout(t) }
  }, [q, day, sort === 'oldest', histTick])

  const starMtg = async (m) => {
    await post(`/meeting/${m.id}/star`, { starred: !m.starred })
    reload()
  }
  const renameMtg = async (m) => {
    const t = await modal.prompt({ title: T('rename'), message: T('mtgName'), value: m.title, maxLength: 40 })
    if (t && t.trim()) { await post(`/meeting/${m.id}/rename`, { title: t.trim() }); reload() }
  }
  const deleteMtg = async (m) => {
    if (!await modal.confirm({ title: T('del'), message: T('delConfirm', m.title || `#${m.id}`), danger: true })) return
    const r = await del(`/meeting/${m.id}`)
    if (r && r.error) { await modal.confirm({ message: T('archBusy'), okText: T('ok') }); return }
    reload()
  }
  // Whatever day is being looked at, a meeting recorded is one of today.
  const start = (options) => {
    setDay(null)
    setCalendar((n) => n + 1)
    return ctl.start(options)
  }

  const date = new Intl.DateTimeFormat(dateLocale(lang), { month: 'numeric', day: 'numeric' })
  const sorts = [
    { value: 'newest', label: T('sortNewest') },
    { value: 'oldest', label: T('sortOldest') },
    { value: 'longest', label: T('sortLongest') },
    { value: 'utts', label: T('sortUtts') },
    { value: 'responds', label: T('sortResponds') },
  ]

  return (
    <>
      {sel ? <History id={sel} onBack={() => setSel(null)} onOpen={setSel} onChanged={reload} onRenamed={onRenamed} histTick={histTick}
                      openIv={openIv} onOpenedIv={onOpenedIv} summarizing={summarizing} llmLocal={llmLocal} navButton={navButton} /> : null}
      {/* Kept while one meeting is open: the day, the search and what was set up stay. */}
      <div className="meetings" hidden={!!sel}>
        <div className="m-left">
          <div className="m-search">
            {sel ? null : navButton}
            <div className="searchwrap">
              <IcSearch size={15} />
              <input placeholder={T('searchPh')} aria-label={T('searchPh')} value={q} onChange={(e) => setQ(e.target.value)} />
            </div>
          </div>
          <MonthCalendar key={calendar} lang={lang} meetings={list} selected={day} onSelect={setDay} />
          {mode === 'idle'
            ? <StartPanel onStart={start} starting={ctl.starting} llmOn={llmOn} llmError={llmError} llmLocal={llmLocal} aiPending={aiPending} />
            : <button type="button" className="back-live" onClick={onShowLive}><span className={'rec-dot' + (paused ? ' off' : '')} />{T(paused ? 'paused' : 'listening')}</button>}
          {status}
        </div>
        <div className="m-main">
          {hits === null && list.length > 1 && (
            <div className="m-tools">
              <PillSelect prefix={<IcSort size={15} />} value={sort} onChange={setSort} options={sorts} title={T('sortBy')} quiet="newest" />
            </div>
          )}
          {hits !== null && hits.map((h, i) => (
            <Row key={'h' + i} m={{ ...h, title: h.title || `#${h.meeting_id}` }} id={h.meeting_id} onOpen={(id) => { setQ(''); setSel(id) }}
                 when={`${date.format(new Date(h.started_at * 1000))} ${clockOf(h.started_at, lang)}`}
                 sub={h.snippet ? <div className="s">{h.snippet}</div> : null} />
          ))}
          {hits === null && <DayList meetings={list} sort={sort} day={day} lang={lang} onOpen={setSel}
                                     onStar={starMtg} onRename={renameMtg} onDelete={deleteMtg} />}
          {hits === null && !fromDay(list, day, sort).length && <div className="empty">{T(loaded ? 'noMeetings' : loaded === false ? 'historyFailed' : 'historyLoading')}</div>}
        </div>
      </div>
    </>
  )
}
