import { useEffect, useRef, useState } from 'react'
import { T, getUiLang } from '../i18n.js'
import { clockOf, fmtDur } from '../components/DayList.jsx'
import { dayLabel, dayOf, listTitle } from '../days.js'
import { api, post, del } from '../api.js'
import { authFetch } from '../auth.js'
import { copyFetched } from '../copyText.js'
import { SignedAudio, SignedLink } from '../components/Signed.jsx'
import Transcript from '../components/Transcript.jsx'
import TopicList from '../components/TopicList.jsx'
import { IcBack, IcCopy, IcDownload, IcEdit, IcSearch, IcThumbUp, IcThumbDown, IcUsers } from '../components/Icons.jsx'
import SpeakerChip from '../components/SpeakerChip.jsx'
import { modal } from '../components/Modal.jsx'
import { isImeKey } from '../keyboard.js'
import DocViewer from '../components/DocViewer.jsx'
import MeetingMemo from '../components/MeetingMemo.jsx'
import { Cites, laneLabel, pick, StanceReply } from '../components/InterventionCard.jsx'
import { useCardLang, LangToggle, useTranslateEnabled, pickText } from '../components/contentLang.jsx'
import PrioBadge from '../components/PrioBadge.jsx'
import SpeakerSheet from '../components/SpeakerSheet.jsx'
import { nextAnonNo } from './Live.jsx'
import { splitFlow, deleteUtt, memberTip } from '../components/splitFlow.js'
import { clock, summaryReasonKey, needsProxyNote } from '../liveStatus.js'

const fmtOff = (s) => { const n = Math.max(0, Math.floor(s || 0)); return `${Math.floor(n / 60)}:${String(n % 60).padStart(2, '0')}` }

// One meeting, after it: what was said on the left, what came of it on the right.
export default function History({ id: sel, onBack, onOpen: setSel, onChanged, onRenamed, histTick, openIv, onOpenedIv, summarizing = [], llmLocal, navButton }) {
  const [detail, setDetail] = useState(null)
  const [filter, setFilter] = useState('')
  const [split, setSplit] = useState(() => { try { const v = parseFloat(localStorage.getItem('mc.histSplit')); return v >= 0.25 && v <= 0.75 ? v : 0.58 } catch { return 0.58 } })
  const hdBodyRef = useRef(null)
  const startSplit = (e) => {
    e.preventDefault()
    const box = hdBodyRef.current ? hdBodyRef.current.getBoundingClientRect() : null
    if (!box) return
    const move = (ev) => {
      const v = Math.min(0.75, Math.max(0.25, (ev.clientX - box.left) / box.width))
      setSplit(v); try { localStorage.setItem('mc.histSplit', String(v)) } catch {}
    }
    const up = () => { window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', up) }
    window.addEventListener('mousemove', move); window.addEventListener('mouseup', up)
  }
  const [activeUid, setActiveUid] = useState(null)
  const [docView, setDocView] = useState(null)
  const [roster, setRoster] = useState(null)
  const [audioSegs, setAudioSegs] = useState([])
  const [nearMisses, setNearMisses] = useState([])
  const segRefs = useRef({})

  const setDetailSafe = (d) => setDetail(d && !d.error ? d : null)
  const reloadDetail = () => { api(`/meeting/${sel}`).then(setDetailSafe) }
  useEffect(() => { if (histTick) reloadDetail() }, [histTick])

  useEffect(() => {
    setDetail(null); setRoster(null); setFilter('')
    api(`/meeting/${sel}`).then(setDetailSafe)
    api(`/meeting/${sel}/roster`).then((r) => setRoster(r && !r.error ? r : null))
    setAudioSegs([]); segRefs.current = {}
    api(`/meeting/${sel}/audio_segments`).then((l) => setAudioSegs(l || []))
    setNearMisses([])
    api(`/meeting/${sel}/near_misses`).then((l) => setNearMisses(l || []))
  }, [sel])

  const [sheet, setSheet] = useState(null)
  const [retrying, setRetrying] = useState(null)  // the meeting whose summary was just asked for
  const [retryError, setRetryError] = useState('')
  useEffect(() => { setRetryError(''); setRetrying(null) }, [sel, histTick])
  const retrySummary = async () => {
    const mid = sel
    setRetryError(''); setRetrying(mid)
    const r = await post(`/meeting/${mid}/summary`)
    if (!r || r.error) { setRetrying(null); setRetryError(r ? r.error : 'connection_error') }
  }
  const [ivOpen, setIvOpen] = useState({})
  const [cardLang, toggleCardLang] = useCardLang()
  const trEnabled = useTranslateEnabled()
  useEffect(() => {
    if (!openIv || !detail || !(detail.interventions || []).some((iv) => iv.id === openIv)) return
    setIvOpen((o) => ({ ...o, [openIv]: true }))
    setTimeout(() => {
      const el = document.getElementById(`iv-${openIv}`)
      if (el) { el.scrollIntoView({ block: 'center', behavior: 'smooth' }); el.classList.add('flash'); setTimeout(() => el.classList.remove('flash'), 1600) }
    }, 150)
    onOpenedIv && onOpenedIv()
  }, [openIv, detail])
  const refreshAll = () => {
    api(`/meeting/${sel}`).then(setDetailSafe)
    api(`/meeting/${sel}/roster`).then((r) => setRoster(r && !r.error ? r : null))
    onChanged()
  }

  const rosterEdit = async (action, sid) => {
    await post(`/meeting/${sel}/roster`, { action, speaker_id: sid })
    api(`/meeting/${sel}/roster`).then((r) => setRoster(r && !r.error ? r : null))
  }
  const addRosterPerson = async () => {
    const people = await api('/speakers')
    const inR = new Set((roster?.participants || []).map((p) => p.id))
    const cands = (people || []).filter((p) => !inR.has(p.id))
    const v = await modal.choose({
      title: T('pickPeople'),
      register: { placeholder: T('secNew'), button: T('registerBtn') },
      options: cands.map((p) => ({ label: p.name, value: p.id, hint: p.has_voice ? '●' : '◌', title: memberTip(p) })),
    })
    if (v === null || v === undefined) return
    if (v && v.register) {
      const m = await post('/speakers', { name: v.register })
      if (m && m.id) rosterEdit('add', m.id)
      return
    }
    rosterEdit('add', v)
  }

  const starMtg = async (m) => {
    await post(`/meeting/${m.id}/star`, { starred: !m.starred })
    reloadDetail()
    onChanged()
  }

  // The title, renamed in place. Left as it was shown, nothing is sent: it is not a rename.
  const [titleEdit, setTitleEdit] = useState(null)  // { was, now }
  const titleDropped = useRef(false)
  useEffect(() => { setTitleEdit(null) }, [sel])
  const commitTitle = async () => {
    const edit = titleEdit
    setTitleEdit(null)
    if (!edit || titleDropped.current) return
    const v = edit.now.trim()
    if (!v || v === edit.was) return
    await post(`/meeting/${sel}/rename`, { title: v })
    reloadDetail()
    onChanged()
  }

  const [dlOpen, setDlOpen] = useState(false)
  const [copied, setCopied] = useState(false)
  // The whole record as the Markdown download has it.
  const copyMeeting = async () => {
    const text = authFetch(`/api/export/${sel}.md`).then((r) => { if (!r.ok) throw new Error('export'); return r.text() })
    if (!await copyFetched(text)) { await modal.confirm({ message: T('copyTextFailed'), okText: T('ok') }); return }
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  const onReassign = async (u) => {
    const { pickSpeaker } = await import('../components/splitFlow.js')
    const v = await pickSpeaker(api, modal, T, u.spk, sel, post)
    if (v === null || v === undefined) return
    await post(`/utterance/${u.uid}/speaker`, { speaker_id: v })
    api(`/meeting/${sel}`).then(setDetailSafe)
    api(`/meeting/${sel}/roster`).then((r) => setRoster(r && !r.error ? r : null))
  }
  const onSplit = async (u) => {
    if (await splitFlow(u, utts, api, post, modal, T, sel)) api(`/meeting/${sel}`).then(setDetailSafe)
  }
  const onDelete = async (u) => {
    if (await deleteUtt(u, del, modal, T)) api(`/meeting/${sel}`).then(setDetailSafe)
  }
  const editUtt = async (u) => {
    const r = await modal.form({
      title: T('edit'),
      fields: [
        { key: 'text', label: T('editSrc'), value: u.text, multiline: true },
        { key: 'translation', label: T('editTrans'), value: u.zh || '', multiline: true },
      ],
    })
    if (!r) return
    await post(`/utterance/${u.uid}/edit`, { text: r.text, translation: r.translation })
    api(`/meeting/${sel}`).then(setDetailSafe)
  }

  const d = detail
  const meetingExportName = (suffix) => {
    const title = String(d?.meeting?.title || '')
      .replace(/[<>:"/\\|?*\x00-\x1f]/g, '-')
      .replace(/\s+/g, ' ')
      .replace(/^[. ]+|[. ]+$/g, '')
      .slice(0, 100)
    return `${title || `meeting-${d?.meeting?.id || ''}`}${suffix}`
  }
  const names = d ? d.speaker_names : {}
  const ivByUtt = {}
  if (d) for (const iv of d.interventions) if (iv.utterance_id) ivByUtt[iv.utterance_id] = iv
  const utts = d ? d.utterances.map((u) => ({
    uid: u.id, spk: u.speaker_id, off: u.start_time,
    name: u.speaker_id < 0 ? T('me') : (names[u.speaker_id] || `話者${u.speaker_id}`),
    named: u.speaker_id < 0 || !!names[u.speaker_id],
    unsure: !!u.unsure,
    lang: u.lang, ts: new Date(u.ts * 1000).toLocaleTimeString(),
    text: u.corrected_text || u.text, revised: !!u.corrected_text,
    zh: u.translation, pendingZh: false,
    marker: ivByUtt[u.id] ? (ivByUtt[u.id].type === 'RESPOND' ? '🔴' : '🟡') : '',
  })) : []
  let pauses = []  // none in a meeting of an earlier version
  try { pauses = JSON.parse(d?.meeting?.pauses || '[]') } catch {}
  const topics = d ? d.topics.map((t) => ({
    range: '', title: t.title, title_src: t.title_src || '', points: JSON.parse(t.points || '[]'),
  })) : []

  const segFor = (off) => {
    let seg = null
    for (const g of audioSegs) { if ((g.start_off || 0) <= off) seg = g; else break }
    return seg || audioSegs[0] || null
  }
  const seek = (off) => {
    const seg = segFor(off)
    if (!seg) return
    for (const [id, el] of Object.entries(segRefs.current)) {
      if (el && String(id) !== String(seg.id)) el.pause()
    }
    const a = segRefs.current[seg.id]
    if (a) { a.currentTime = Math.max(0, off - (seg.start_off || 0)); a.play() }
  }

  const onTimeUpdate = (seg) => () => {
    const a = segRefs.current[seg.id]
    if (!a || a.paused || !utts.length) return
    const t = (seg.start_off || 0) + a.currentTime
    let cur = null
    for (const u of utts) { if (u.off <= t) cur = u; else break }
    if (cur && cur.uid !== activeUid) {
      setActiveUid(cur.uid)
      document.getElementById(`utt-${cur.uid}`)?.scrollIntoView({ block: 'center', behavior: 'smooth' })
    }
  }

  const jumpTo = (uid) => {
    if (!uid) return
    setFilter('')
    const u = utts.find((x) => x.uid === uid)
    if (u) {
      const seg = segFor(u.off)
      const a = seg && segRefs.current[seg.id]
      if (a) a.currentTime = Math.max(0, u.off - (seg.start_off || 0))
    }
    setActiveUid(uid)
    requestAnimationFrame(() => {
      const el = document.getElementById(`utt-${uid}`)
      if (el) {
        el.scrollIntoView({ block: 'center', behavior: 'smooth' })
        el.classList.add('flash')
        setTimeout(() => el.classList.remove('flash'), 1600)
      }
    })
  }
  const summary = d ? JSON.parse(d.meeting.summary || '[]') : []
  const todos = d ? JSON.parse(d.meeting.todos || '[]') : []
  const decisions = d ? JSON.parse(d.meeting.decisions || '[]') : []

  const back = <button type="button" className="icon-btn" onClick={onBack} title={T('back')} aria-label={T('back')}><IcBack size={17} /></button>
  return (
    <div className="history">
      <div className={'hist-detail' + (d ? ' split' : '')}>
        {!d && <div className="detail-head">{navButton}{back}</div>}
        {d && (
          <>
            <div className="detail-head">
              {navButton}{back}
              <div className="dh-title">
                {titleEdit !== null
                  ? <input className="title-edit" autoFocus value={titleEdit.now} maxLength={40} aria-label={T('mtgName')}
                           onChange={(e) => setTitleEdit({ ...titleEdit, now: e.target.value })} onBlur={commitTitle}
                           onKeyDown={(e) => {
                             if (e.key === 'Enter' && !isImeKey(e)) commitTitle()
                             if (e.key === 'Escape' && !isImeKey(e)) { titleDropped.current = true; setTitleEdit(null) }
                           }} />
                  : <h2><button type="button" className="title-btn" title={T('renameMtgTip')}
                                onClick={() => { const was = listTitle(d.meeting) || `#${d.meeting.id}`; titleDropped.current = false; setTitleEdit({ was, now: was }) }}>
                      {listTitle(d.meeting) || `#${d.meeting.id}`}
                    </button></h2>}
                <span className="date">{dayLabel(dayOf(d.meeting.started_at), getUiLang())} {clockOf(d.meeting.started_at, getUiLang())}{d.meeting.duration ? ` · ${fmtDur(d.meeting.duration)}` : ''}</span>
              </div>
              {trEnabled ? <LangToggle lang={cardLang} onToggle={toggleCardLang} /> : null}
              {d.prev_title ? (
                <span className="series-chip on" title={T('prevMeeting')} onClick={() => setSel(d.meeting.prev_meeting_id)}>
                  ↩ {T('prevMeeting')}: {d.prev_title}
                </span>
              ) : null}
              <span style={{ flex: 1 }} />
              <button type="button" className={'icon-btn star-toggle' + (d.meeting.starred ? ' on' : '')}
                      title={d.meeting.starred ? T('unstar') : T('star')} aria-label={d.meeting.starred ? T('unstar') : T('star')}
                      onClick={() => starMtg(d.meeting)}>{d.meeting.starred ? '★' : '☆'}</button>
              <button type="button" className="icon-btn" onClick={copyMeeting} title={T(copied ? 'copied' : 'copy')} aria-label={T(copied ? 'copied' : 'copy')}>
                {copied ? '✓' : <IcCopy size={16} />}
              </button>
              <div className="dl-menu-wrap">
                <button type="button" className="icon-btn" onClick={() => setDlOpen((o) => !o)} title={T('download')} aria-label={T('download')} aria-expanded={dlOpen}>
                  <IcDownload size={16} />
                </button>
                {dlOpen && (
                  <>
                    <div className="menu-backdrop" onClick={() => setDlOpen(false)} />
                    <div className="dl-menu" onClick={() => setDlOpen(false)}>
                      <SignedLink url={`/api/export/${d.meeting.id}.md?filename=${encodeURIComponent(meetingExportName('.md'))}`} download={meetingExportName('.md')}>{T('exportMd')}</SignedLink>
                      <SignedLink url={`/api/export/${d.meeting.id}.srt?filename=${encodeURIComponent(meetingExportName('.srt'))}`} download={meetingExportName('.srt')}>{T('exportSrt')}</SignedLink>
                      {audioSegs.map((g, i) => (
                        <SignedLink key={g.id} url={g.url} download>
                          {T('exportAudio')}{audioSegs.length > 1 ? ` · ${T('audioPart', i + 1)}` : ''}
                        </SignedLink>
                      ))}
                    </div>
                  </>
                )}
              </div>
            </div>
            {d.meeting.status === 'live' && (
              <div className="arch-banner">{T('archDetailHint')}</div>
            )}
            {(d.meeting.missing_audio || '').split(',').filter(Boolean).map((part) => (
              <div className="arch-banner" data-missing={part} key={part}>{T(`missing_${part}`)}</div>
            ))}
            {roster && (roster.me || roster.participants.length > 0 || (roster.anons || []).length > 0 || roster.unknown > 0) && (
              <div className="attached-row" style={{ marginBottom: 8 }}>
                <span className="rb-title icon" role="img" title={T('participants')} aria-label={T('participants')}><IcUsers size={15} /></span>
                {roster.me && <span className="ctx-chip me" title={T('sheetCount', roster.me.count)}>{roster.me.name || T('me')}</span>}
                {[...roster.participants.map((p) => ({ ...p, _named: true })),
                  ...(roster.anons || []).map((a) => ({ ...a, _named: false }))].map((p) => (
                  <span key={p.id} className={'ctx-chip spk-chip' + (p._named ? '' : ' unknown')} title={T('editSpeaker')}
                        onClick={() => setSheet({ spk: p.id, name: p.name, named: !!p._named })}>
                    {p.name}{p._named && !p.has_voice ? ' ◌' : ''}
                  </span>
                ))}
                {Array.from({ length: roster.unknown }, (_, i) => (
                  <span key={'u' + i} className="ctx-chip unknown">{T('spkDefault', nextAnonNo(roster.anons) + i)}</span>
                ))}
                <span className="ctx-chip add" title={T('addParticipant')} onClick={addRosterPerson}>＋</span>
              </div>
            )}
            {(d.contexts || []).length > 0 && (
              <div className="attached-row" style={{ marginBottom: 10 }}>
                {d.contexts.map((c) => c.exists ? (
                  <span key={c.id} className="ctx-chip clickable" onClick={() => setDocView(c)}>📄 {c.name}
                    <PrioBadge value={c.priority} onChange={async (v) => {
                      await post(`/meeting/${d.meeting.id}/context/${c.id}/priority`, { priority: v })
                      api(`/meeting/${sel}`).then(setDetailSafe)
                    }} />
                  </span>
                ) : (
                  <span key={c.id} className="ctx-chip deleted" title={T('ctxDeleted')}>📄 {c.name} · {T('ctxDeleted')}</span>
                ))}
              </div>
            )}
            {audioSegs.length > 0 && <div className="audio-dock">
            {audioSegs.map((g, i) => (
              <div key={g.id} className="audio-seg">
                {audioSegs.length > 1 && (
                  <span className="as-label">{T('audioPart', i + 1)} · {`${String(Math.floor((g.start_off || 0) / 60)).padStart(2, '0')}:${String(Math.floor((g.start_off || 0) % 60)).padStart(2, '0')}`}〜</span>
                )}
                <SignedAudio refTo={(el) => { segRefs.current[g.id] = el }} controls preload="metadata"
                       url={g.url} onTimeUpdate={onTimeUpdate(g)}
                       onPlay={() => { for (const [id, el] of Object.entries(segRefs.current)) if (el && String(id) !== String(g.id) && !el.paused) el.pause() }} />
              </div>
            ))}
            </div>}
            <div className="hd-body" ref={hdBodyRef}>
            <div className="hd-left" style={{ flex: `${split} 1 0%` }}>
            <div className="section-title">
              <div className="searchwrap line-filter">
                <IcSearch size={14} />
                <input className="inline-filter" aria-label={T('filterPh')} value={filter}
                       onChange={(e) => setFilter(e.target.value)} />
              </div>
            </div>
            <div className="hd-tr">
              <Transcript utterances={filter.trim()
                            ? utts.filter((u) => (u.text + (u.zh || '') + u.name).toLowerCase().includes(filter.toLowerCase()))
                            : utts}
                          pauses={filter.trim() ? [] : pauses}
                          onSeek={audioSegs.length ? seek : null} onEdit={editUtt} onReassign={onReassign} onSplit={onSplit} onDelete={onDelete} activeUid={activeUid} />
            </div>
            </div>
            <div className="col-resizer hd-resizer" onMouseDown={startSplit} />
            <div className="hd-right" style={{ flex: `${1 - split} 1 0%` }}>
            {(d.recording === 'copy' || d.recording === 'copy_part') && (
              <div className="card summary-failed" role="alert" data-notice="recording-in-copy">
                <strong>{d.recording === 'copy' ? T('unrecoveredBanner', 1) : T(d.recording_held ? 'recordingHeldBanner' : 'copyPartBanner')}</strong>
              </div>
            )}
            {d.recording_saved === 'part' && d.recording_stopped_at && (
              <div className="card summary-failed" role="status" data-notice="recording-first-part">
                <strong>{T(d.recording_from_copy ? 'recordingSavedUpTo' : 'recordingFirstPartOnly', clock(d.recording_stopped_at))}</strong>
              </div>
            )}
            {d.recording === 'lost' && (
              <div className="card summary-failed" role="alert" data-notice="recording-lost">
                <strong>{T(d.recording_held ? 'recordingHeldBanner' : d.text_kept ? 'recordingLostTextKept' : 'recordingLost')}</strong>
              </div>
            )}
            {d.meeting.summary_error && (() => {
              const busy = retrying === d.meeting.id || summarizing.includes(d.meeting.id)
              const code = retryError || d.meeting.summary_error
              const incomplete = d.meeting.summary_error === 'lines_unsaved'  // made, without some lines
              return (
                <div className="card summary-failed" role="alert" data-notice="summary-failed">
                  <strong>{T(incomplete ? 'summaryIncompleteTitle' : 'summaryFailedTitle')}</strong>
                  <div>{code === 'busy' ? T('summaryBusy') : T(summaryReasonKey(code))}{needsProxyNote(code, llmLocal) ? ' ' + T('proxyNote') : ''}</div>
                  {!incomplete && <div className="hint">{T(d.recording === 'saved' ? 'summaryUnaffected' : 'transcriptUnaffected')}</div>}
                  <button className="primary" disabled={busy} onClick={retrySummary}>{T(busy ? 'summaryRetrying' : 'summaryRetry')}</button>
                </div>
              )
            })()}
            {summary.length > 0 && (
              <>
                <div className="section-title">{T('meetingSummary')}</div>
                <div className="card" style={{ padding: '12px 16px', marginBottom: 4 }}>
                  {summary.map((s, i) => (
                    <div className="ref-point" key={i}>
                      <span className="txt">{pickText(s, cardLang)}{s.native ? <span className="native">{s.native}</span> : null}</span>
                      {s.uid ? <span className="jump" title={T('jumpTo')} onClick={() => jumpTo(s.uid)}>↗</span> : null}
                    </div>
                  ))}
                </div>
              </>
            )}
            {decisions.length > 0 && (
              <>
                <div className="section-title">{T('decisions')}</div>
                <div className="card" style={{ padding: '12px 16px', marginBottom: 4 }}>
                  {decisions.map((s, i) => (
                    <div className="ref-point" key={i}>
                      <span className="cb">✔</span>
                      <span className="txt">{pickText(s, cardLang)}{s.native ? <span className="native">{s.native}</span> : null}</span>
                      {s.uid ? <span className="jump" title={T('jumpTo')} onClick={() => jumpTo(s.uid)}>↗</span> : null}
                    </div>
                  ))}
                </div>
              </>
            )}
            {todos.length > 0 && (
              <>
                <div className="section-title">{T('todoTitle')}</div>
                <div className="card" style={{ padding: '12px 16px', marginBottom: 4 }}>
                  {todos.map((s, i) => (
                    <div className="ref-point todo" key={i}>
                      <span className="cb">☐</span>
                      <span className="txt">
                        {s.owner ? <span className={'td-owner' + (s.owner === 'me' ? ' me' : '')}>{s.owner === 'me' ? T('me') : s.owner}</span> : null}
                        {pickText(s, cardLang)}{s.native ? <span className="native">{s.native}</span> : null}
                      </span>
                      {s.uid ? <span className="jump" title={T('jumpTo')} onClick={() => jumpTo(s.uid)}>↗</span> : null}
                    </div>
                  ))}
                </div>
              </>
            )}
            <div className="section-title with-icon"><IcEdit size={13} /> {T('memo')}</div>
            <div className="card" style={{ padding: '10px 14px', marginBottom: 4 }}>
              <MeetingMemo meetingId={d.meeting.id} />
            </div>
            {nearMisses.length > 0 && (
              <>
                <div className="section-title">{T('nearMiss')} · {nearMisses.length}</div>
                <div className="hint" style={{ marginTop: -4 }}>{T('nearMissHint')}</div>
                {nearMisses.map((nm) => (
                  <div key={nm.id} className={'nm-card' + (nm.verdict ? ' done ' + nm.verdict : '')}>
                    <div className="q" onClick={() => nm.utterance_id && jumpTo(nm.utterance_id)} style={{ cursor: nm.utterance_id ? 'pointer' : 'default' }}>
                      {nm.by_speaker}: {nm.text}
                    </div>
                    <div className="meta">
                      {nm.lane ? <span>{laneLabel(nm.lane)}</span> : null}
                      {nm.why ? <span> · {nm.why}</span> : null}
                      <span> · {T('nmLLM', nm.llm_type || 'NONE', Math.round((nm.confidence || 0) * 100) + '%')}</span>
                    </div>
                    {nm.reason ? (
                      <div className="meta nm-reason">{T('nmWhyNot')}: {T('nmr_' + nm.reason)}
                        {nm.detail && (nm.reason === 'threshold' || nm.reason === 'cap') ? ` (${nm.detail})` : ''}</div>
                    ) : null}
                    {!nm.verdict && <div className="acts thumbs">
                      <button className={'thumb' + (nm.verdict === 'should' ? ' on' : '')} title={T('nmShould')} aria-label={T('nmShould')}
                              onClick={async () => { await post(`/near_miss/${nm.id}/verdict`, { verdict: 'should' }); api(`/meeting/${sel}/near_misses`).then((l) => setNearMisses(l || [])) }}><IcThumbUp size={16} filled={nm.verdict === 'should'} /></button>
                      <button className={'thumb' + (nm.verdict === 'no' ? ' on' : '')} title={T('nmNo')} aria-label={T('nmNo')}
                              onClick={async () => { await post(`/near_miss/${nm.id}/verdict`, { verdict: 'no' }); api(`/meeting/${sel}/near_misses`).then((l) => setNearMisses(l || [])) }}><IcThumbDown size={16} filled={nm.verdict === 'no'} /></button>
                    </div>}
                  </div>
                ))}
              </>
            )}
            {d.interventions.length > 0 && (
              <>
                <div className="section-title">{T('interventions')}</div>
                {d.interventions.map((iv) => {
                  const open = !!ivOpen[iv.id]
                  const toggle = () => setIvOpen((o) => ({ ...o, [iv.id]: !open }))
                  const cls = { RESPOND: '', CONSIDER: 'consider', CONTRIBUTE: 'contribute', ASK: 'ask' }[iv.type] || 'consider'
                  const lbl = { RESPOND: T('yourTurn'), CONSIDER: T('consider'), CONTRIBUTE: T('kindCONTRIBUTE'), ASK: T('kindASK') }[iv.type] || T('consider')
                  const parse = (s, dflt) => { try { const v = JSON.parse(s || ''); return v == null ? dflt : v } catch { return dflt } }
                  const k = utts.findIndex((u) => u.uid === iv.utterance_id)
                  const ctxLines = k >= 0 ? utts.slice(Math.max(0, k - 2), k + 1) : []
                  const pk = pick(iv, cardLang)
                  const points = pk.points
                  return (
                    <div key={iv.id} id={`iv-${iv.id}`} className={'mini-iv hist ' + cls + (open ? ' open' : '')}>
                      <div className="h" onClick={toggle}>{lbl}{(() => { const u = utts.find((x) => x.uid === iv.utterance_id); return u && u.off != null ? <span className="at">{fmtOff(u.off)}</span> : null })()}
                        {iv.verdict ? <span className="rated" title={iv.verdict === 'good' ? T('ivGood') : T('ivBad')}>{iv.verdict === 'good' ? <IcThumbUp size={12} filled /> : <IcThumbDown size={12} filled />}</span> : null}
                        <span className="chev">{open ? '▴' : '▾'}</span></div>
                      {pk.ask ? <div className="ask-native" onClick={toggle}>{pk.ask}</div> : null}
                      <div className="q" onClick={toggle}>{iv.by_speaker}: {pk.question}</div>
                      {open && (
                        <div className="iv-detail">
                          {ctxLines.length > 0 && (
                            <div className="ctx-lines">
                              <div className="ctx-k">{T('ctxLbl')}</div>
                              {ctxLines.map((u) => (
                                <div key={u.uid} className={'cl' + (u.uid === iv.utterance_id ? ' trig' : '')} onClick={() => jumpTo(u.uid)}>
                                  <span className="who"><SpeakerChip spk={u.spk} name={u.name} named={u.named} unsure={u.unsure} /></span><span className="tx">{cardLang === 'src' ? u.text : (u.zh || u.text)}</span>
                                </div>
                              ))}
                            </div>
                          )}
                          {((pk.why || iv.why) || points.length > 0) && (() => {
                            const reason = (
                              <>
                                <div className="sec-k">{T('whySecLbl')}</div>
                                {(pk.why || iv.why) ? <div className="why-line">{pk.why || iv.why}</div> : null}
                                {points.length > 0 && <div className="ctx">{points.map((c, i) => <div key={i}>· {c}</div>)}</div>}
                              </>
                            )
                            return pk.ask
                              ? <details className="why iv-sec folded"><summary className="why-btn">{T('explainDetails')}</summary>{reason}</details>
                              : <div className="why iv-sec">{reason}</div>
                          })()}
                          <div className="a iv-sec">
                            <div className="sec-k">{T('replyLbl')}</div>
                            <StanceReply iv={iv} lang={cardLang} />
                            <Cites sources={parse(iv.sources, {})} onDoc={(m) => setDocView({ id: m.id, name: m.name })} onUtt={jumpTo} />
                          </div>
                        </div>
                      )}
                      {!iv.verdict && <div className="acts thumbs">
                        <button className={'thumb' + (iv.verdict === 'good' ? ' on' : '')} title={T('ivGood')} aria-label={T('ivGood')}
                                onClick={async () => { await post(`/intervention/${iv.id}/verdict`, { verdict: 'good' }); reloadDetail() }}><IcThumbUp size={16} filled={iv.verdict === 'good'} /></button>
                        <button className={'thumb' + (iv.verdict === 'bad' ? ' on' : '')} title={T('ivBad')} aria-label={T('ivBad')}
                                onClick={async () => { await post(`/intervention/${iv.id}/verdict`, { verdict: 'bad' }); reloadDetail() }}><IcThumbDown size={16} filled={iv.verdict === 'bad'} /></button>
                      </div>}
                    </div>
                  )
                })}
              </>
            )}
            {topics.length > 0 && (
              <>
                <div className="section-title">{T('topics')}</div>
                <TopicList topics={topics} onJump={jumpTo} lang={cardLang} />
              </>
            )}
            </div>
            </div>
            <SpeakerSheet open={!!sheet} spk={sheet?.spk} name={sheet?.name} named={!!sheet?.named}
                          meetingId={sel} mode="history" suggest={null}
                          count={sheet ? utts.filter((u) => u.spk === sheet.spk && !u.unsure).length : 0}
                          onClose={() => setSheet(null)} onRenamed={onRenamed} onChanged={refreshAll} />
          </>
        )}
      </div>
      <DocViewer doc={docView} onClose={() => setDocView(null)} />
    </div>
  )
}
