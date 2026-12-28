import { useEffect, useState } from 'react'
import { T, getUiLang } from '../i18n.js'
import { api, post, del } from '../api.js'
import { modal } from '../components/Modal.jsx'
import MonthCalendar, { thisMonth } from '../components/MonthCalendar.jsx'
import DayList, { Row, clockOf } from '../components/DayList.jsx'
import StartPanel from '../components/StartPanel.jsx'
import PillSelect from '../components/PillSelect.jsx'
import { IcSearch, IcSort } from '../components/Icons.jsx'
import { dayKey, shortDate } from '../days.js'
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
  const [day, setDay] = useState(null)  // the one day listed; null: everything up to today
  const [month, setMonth] = useState(thisMonth)  // the calendar's
  const lang = getUiLang()

  const reload = () => {
    api('/history').then((l) => { if (l) setList(l); setLoaded((was) => Boolean(l) || was === true) })
  }
  useEffect(() => { reload() }, [histTick, mode])
  useEffect(() => { if (openId) { setSel(openId); onOpened && onOpened() } }, [openId])
  useEffect(() => { setSel(null) }, [homeTick])

  // A search is of every meeting: no day is chosen while there are words, and the one
  // that was comes back when they are cleared.
  const searching = q.trim() !== ''
  const chooseDay = (key) => { setQ(''); setDay(key) }
  useEffect(() => {
    if (!q.trim()) { setHits(null); return }
    let current = true  // an answer for other words is dropped
    const t = setTimeout(() => api(`/search?q=${encodeURIComponent(q)}`).then((r) => { if (current) setHits(r) }), 300)
    return () => { current = false; clearTimeout(t) }
  }, [q, histTick])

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
    chooseDay(null)
    setMonth(thisMonth())
    return ctl.start(options)
  }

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
              <input aria-label={T('searchPh')} value={q} onChange={(e) => setQ(e.target.value)} />
            </div>
          </div>
          <MonthCalendar lang={lang} meetings={list} month={month} onMonth={setMonth} searching={searching}
                         selected={searching ? null : day} onSelect={chooseDay} />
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
                 when={`${shortDate(h.started_at, lang)} ${clockOf(h.started_at, lang)}`}
                 sub={h.snippet ? <div className="s">{h.snippet}</div> : null} />
          ))}
          {hits === null && <DayList meetings={list} sort={sort} day={day} month={dayKey(month).slice(0, 7)} lang={lang} onOpen={setSel}
                                     onStar={starMtg} onRename={renameMtg} onDelete={deleteMtg} />}
          {hits === null && !list.length && <div className="empty">{T(loaded ? 'noMeetings' : loaded === false ? 'historyFailed' : 'historyLoading')}</div>}
        </div>
      </div>
    </>
  )
}
