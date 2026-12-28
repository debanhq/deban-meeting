import { useEffect, useRef, useState } from 'react'
import { isImeKey } from '../keyboard.js'
import { T, getUiLang } from '../i18n.js'
import { api, post, upload, uploadErrorKey } from '../api.js'
import { memberTip } from './splitFlow.js'
import { IcUpload, IcDoc, IcX, IcUsers, IcLanguage, IcWave } from './Icons.jsx'
import { modal } from './Modal.jsx'
import PrioBadge from './PrioBadge.jsx'
import { needsProxyNote } from '../liveStatus.js'
import { listTitle, shortDate } from '../days.js'
import { MEETING_LANGUAGES } from '../consentFlow.js'

// A meeting's title on a small label: without the time it may begin with.
const shortTitle = (title) => listTitle({ title, title_by: /^\d{4}-/.test(title) ? 'auto' : '' })

// The record button and, under it, what can be set before a meeting: who, which
// documents, which languages, and the sound. None of it has to be filled in.
export default function StartPanel({ onStart, starting, llmOn, llmError, llmLocal, aiPending }) {
  const [open, setOpen] = useState('')  // '', 'people', 'docs', 'lang' or 'sound'
  const [selected, setSelected] = useState([])
  const [prios, setPrios] = useState({})
  const [brief, setBrief] = useState('')
  const [record, setRecord] = useState(false)
  const [mic, setMic] = useState(false)
  const [translate, setTranslate] = useState(true)
  const [srcLang, setSrcLang] = useState('ja')
  const [outLang, setOutLang] = useState('zh')
  // Nothing is shown as the meeting's language while none has been chosen or found.
  const showLanguages = (c) => {
    if (!c) return
    setSrcLang(c.first_lang === 'none' ? '' : c.src_lang)
    setOutLang(c.out_lang)
  }
  useEffect(() => { api('/settings').then((c) => {
    if (!c) return
    setTranslate(c.translate_default !== false)
    showLanguages(c)
  }) }, [])
  const saveLanguage = (patch) => {
    if (patch.src_lang) setSrcLang(patch.src_lang)
    if (patch.out_lang) setOutLang(patch.out_lang)
    post('/settings', patch)
  }
  const saveTranslateDefault = (value) => {
    setTranslate(value)
    post('/settings', { translate_default: value })
  }
  const [people, setPeople] = useState([])
  const [chosen, setChosen] = useState([])
  const [nameInput, setNameInput] = useState('')
  const [newName, setNewName] = useState('')
  const [unknown, setUnknown] = useState(0)
  const [drawer, setDrawer] = useState(null)
  const [lib, setLib] = useState([])
  const [libQ, setLibQ] = useState('')
  const [prevId, setPrevId] = useState(null)
  const [prev, setPrev] = useState(null)
  const [suggested, setSuggested] = useState(null)
  const fileRef = useRef(null)
  // Whether sound is kept is chosen here for the next meeting alone; this panel is made
  // anew after it, with the setting's choice again. The setting itself is changed in Settings
  // (and by the Orca plugin), and a change there shows here too.
  const setting = useRef(false)
  const micSetting = useRef(null)  // the microphone's button goes the same way: off in Settings is off here
  useEffect(() => {
    const follow = (value) => {
      // The service repeats the setting whenever any setting is saved: only a change counts.
      if (!!value === setting.current) return
      setting.current = !!value
      setRecord(!!value)
    }
    const followMic = (value) => {
      const on = value !== false
      if (on === micSetting.current) return
      micSetting.current = on
      setMic(on)
    }
    api('/settings').then((c) => {
      follow((c || {}).record_audio)
      if (c) followMic(c.mic_enabled)
    })
    api('/speakers').then((l) => setPeople(l || []))
    const changed = ({ detail }) => {
      if ('record_audio' in detail) follow(detail.record_audio)
      if ('mic_enabled' in detail) followMic(detail.mic_enabled)
      if ('src_lang' in detail) api('/settings').then(showLanguages)
    }
    window.addEventListener('deban-settings', changed)
    return () => window.removeEventListener('deban-settings', changed)
  }, [])

  const prefilled = useRef({ ctx: [], parts: [] })
  const pickPrev = async (mid) => {
    setPrevId(mid)
    if (!mid) {
      const { ctx, parts } = prefilled.current
      setSelected((s) => s.filter((c) => !ctx.includes(c.id)))
      setPrios((p) => Object.fromEntries(Object.entries(p).filter(([k]) => !ctx.includes(Number(k)))))
      setChosen((s) => s.filter((id) => !parts.includes(id)))
      prefilled.current = { ctx: [], parts: [] }
      setPrev(null)
      return
    }
    const p = await api(`/meeting/${mid}/prefill`)
    if (!p || !p.last) return
    setPrev(p.last); setSuggested(null)
    prefilled.current = { ctx: (p.contexts || []).map((c) => c.id), parts: p.participants || [] }
    if (p.participants?.length) setChosen((s) => [...new Set([...s, ...p.participants])])
    if (p.contexts?.length) {
      setSelected((s) => [...s, ...p.contexts.filter((c) => !s.some((x) => x.id === c.id)).map((c) => ({ id: c.id, name: c.name }))].slice(0, 5))
      setPrios((pr) => ({ ...pr, ...Object.fromEntries(p.contexts.map((c) => [c.id, c.priority])) }))
    }
  }
  const choosePrev = async () => {
    const list = await api('/history')
    const done = (list || []).filter((m) => m.status === 'done')
    const pids = new Set(done.flatMap((m) => String(m.participant_ids || '').split(',').filter(Boolean)))
    const pOpts = people.filter((p) => pids.has(String(p.id))).map((p) => ({ value: p.id, label: p.name }))
    const ymd = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
    const opts = done.map((m) => {
      const d = new Date(m.started_at * 1000)
      return {
        value: m.id, label: `${m.title || `#${m.id}`}`, hint: d.toLocaleDateString() + (m.utterances ? ` · ${m.utterances}${T('utt')}` : ''),
        meta: { day: ymd(d), parts: String(m.participant_ids || '').split(',') },
      }
    })
    const v = await modal.choose({
      title: T('prevPick'), options: opts, searchPh: T('searchMeetingsPh'), searchable: true,
      filters: [
        { key: 'day', type: 'date', label: T('filterDate'), match: (meta, v) => meta.day === v },
        ...(pOpts.length ? [{ key: 'p', type: 'multi', label: T('filterParticipant'), options: pOpts, match: (meta, vs) => vs.every((v) => meta.parts.includes(String(v))) }] : []),
      ],
    })
    if (v != null) pickPrev(v)
  }
  useEffect(() => {
    if (prevId || chosen.length === 0) { setSuggested(null); return }
    api(`/meeting/suggest_prev?participants=${chosen.join(',')}`).then((r) => setSuggested(r && r.id ? r : null))
  }, [chosen, prevId])

  const togglePerson = (id) => setChosen((s) => s.includes(id) ? s.filter((x) => x !== id) : [...s, id])
  const addPerson = async () => {
    const v = newName.trim()
    if (!v) return
    const exact = people.find((p) => p.name === v)
    if (exact) {
      setChosen((s) => s.includes(exact.id) ? s : [...s, exact.id])
    } else {
      const row = await post('/speakers', { name: v })
      if (row && row.id) {
        setPeople((p) => p.some((x) => x.id === row.id) ? p : [...p, row])
        setChosen((s) => s.includes(row.id) ? s : [...s, row.id])
      }
    }
    setNewName('')
  }

  const MAX_CTX = 5
  const addSel = (row) => setSelected((s) => s.some((x) => x.id === row.id) || s.length >= MAX_CTX ? s : [...s, row])
  const rmSel = (id) => setSelected((s) => s.filter((x) => x.id !== id))

  const doUpload = async (f) => {
    if (!f) return
    if (f.size > 10 * 1024 * 1024) { await modal.confirm({ message: T('uploadTooLarge'), okText: T('ok') }); return }
    const row = await upload('/context', f)
    if (row && row.error) { await modal.confirm({ message: T(uploadErrorKey(row.error)), okText: T('ok') }); return }
    if (row && row.id) addSel(row)
  }
  const openLib = async () => {
    setLib(await api('/context') || [])
    setDrawer('lib')
  }
  const openPeople = async () => {
    setPeople(await api('/speakers') || [])
    setDrawer('people')
  }

  const language = MEETING_LANGUAGES.find((l) => l.value === srcLang)  // none chosen or found: the globe
  const option = (name, label, icon, count, off) => (
    <button type="button" className={'opt' + (off ? ' off' : '') + (open === name ? ' open' : '')} data-option={name}
            title={label} aria-label={label} aria-expanded={open === name} onClick={() => setOpen(open === name ? '' : name)}>
      {icon}{count ? <span className="count">{count}</span> : null}
    </button>
  )
  const onOff = (label, checked, change, disabled, cls) => (
    <div className={'pop-row' + (cls ? ' ' + cls : '')} title={disabled ? T('aiUnavailable') : undefined}>
      <span>{label}</span>
      <label className="switch">
        <input type="checkbox" aria-label={label} checked={checked} disabled={disabled} onChange={(e) => change(e.target.checked)} />
        <span className="tr" />
      </label>
    </div>
  )

  return (
    <div className="start-panel">
      <button type="button" className="start-btn" disabled={starting} onClick={() => {
        setOpen('')
        onStart({ context_ids: selected.map((c) => c.id), context_prios: prios, brief, participants: chosen, record, unknown,
                  translate: llmOn && translate, mic, prev_meeting_id: prevId })
      }}>
        <span className="rec-dot" />{T('recMeeting')}
      </button>
      {window.__DEBAN_DESKTOP__ !== true && <p className="hint capture-hint">{T('captureChooserHint')}</p>}
      <div className="opts">
        {option('people', T('participants'), <IcUsers size={18} />, chosen.length + unknown || (prevId ? '↩' : 0))}
        {option('docs', T('attachContext'), <IcDoc size={18} />, selected.length || (brief.trim() ? '✎' : 0))}
        {option('lang', T('langSrc'), language ? <span className="opt-lang">{T(language.key)}</span> : <IcLanguage size={18} />)}
        {option('sound', T('recordThis'), <IcWave size={18} />, 0, !record)}
      </div>
      <input ref={fileRef} type="file" style={{ display: 'none' }}
             accept=".pdf,.md,.markdown,.txt,.docx,.pptx"
             onChange={(e) => { doUpload(e.target.files[0]); e.target.value = '' }} />
      {open === 'people' && (
        <div className="opt-pop" role="group" aria-label={T('participants')}>
          <div className="attached-row">
            {chosen.map((id) => {
              const p = people.find((x) => x.id === id)
              return (
                <span key={id} className="ctx-chip">{p ? p.name : `#${id}`}{p && !p.has_voice ? ' ◌' : ''}
                  <span className="chip-x" onClick={() => togglePerson(id)}><IcX size={11} /></span>
                </span>
              )
            })}
            {Array.from({ length: unknown }, (_, i) => (
              <span key={'u' + i} className="ctx-chip unknown">{T('spkDefault', i + 1)}
                <span className="chip-x" onClick={() => setUnknown((n) => n - 1)}><IcX size={11} /></span>
              </span>
            ))}
            <button type="button" className="ctx-chip add" onClick={openPeople} title={T('pickPeople')} aria-label={T('pickPeople')}>＋</button>
          </div>
          {/* The meeting this one carries on from: the one that looks likely is one press away. */}
          <div className="ctx-actions">
            {prevId ? (
              <span className="ctx-chip series on">↩ {prev?.title ? shortTitle(prev.title) : `#${prevId}`}
                <span className="chip-x" onClick={() => pickPrev(null)}><IcX size={11} /></span>
              </span>
            ) : suggested ? (
              <button type="button" className="ctx-chip add prev-chip" onClick={() => pickPrev(suggested.id)}
                      aria-label={T('prevSuggest', suggested.title || `#${suggested.id}`, new Date(suggested.started_at * 1000).toLocaleDateString())}>
                ↩ {suggested.title ? shortTitle(suggested.title) : `#${suggested.id}`} {shortDate(suggested.started_at, getUiLang())}
              </button>
            ) : null}
            {prevId || suggested
              ? <button type="button" className="ghost" onClick={choosePrev} title={T('prevPick')} aria-label={T('prevPick')}>…</button>
              : <button type="button" className="ghost" onClick={choosePrev}>↩ {T('prevPick')}</button>}
          </div>
          {prev && <div className="hint">{T('prevBriefHint')}</div>}
        </div>
      )}
      {open === 'docs' && (
        <div className="opt-pop" role="group" aria-label={T('attachContext')}>
          <textarea rows={4} value={brief} placeholder={T('briefPh')} aria-label={T('brief')} maxLength={2000}
                    onChange={(e) => setBrief(e.target.value)} />
          {selected.length > 0 && (
            <div className="attached-row">
              {selected.map((c) => (
                <span key={c.id} className="ctx-chip"><IcDoc size={12} /> {c.name}
                  <PrioBadge value={prios[c.id]} onChange={(v) => setPrios((p) => ({ ...p, [c.id]: v }))} />
                  <span className="chip-x" onClick={() => rmSel(c.id)}><IcX size={11} /></span>
                </span>
              ))}
            </div>
          )}
          <div className="ctx-actions">
            <button type="button" className="ghost" disabled={selected.length >= MAX_CTX} title={selected.length >= MAX_CTX ? T('ctxLimit') : undefined}
                    onClick={() => fileRef.current.click()}><IcUpload size={13} /> {T('uploadFile').replace('＋ ', '')}</button>
            <button type="button" className="ghost" disabled={selected.length >= MAX_CTX} title={selected.length >= MAX_CTX ? T('ctxLimit') : undefined}
                    onClick={openLib}><IcDoc size={13} /> {T('importLib')}</button>
          </div>
          {selected.length >= MAX_CTX ? <div className="hint">{T('ctxLimit')}</div> : null}
        </div>
      )}
      {open === 'lang' && (
        <div className="opt-pop" role="group" aria-label={T('langSrc')}>
          <div className="pop-row">
            <span>{T('langSrc')}</span>
            <select aria-label={T('langSrc')} value={srcLang} onChange={(e) => saveLanguage({ src_lang: e.target.value })}>
              {!srcLang && <option value="">—</option>}
              {MEETING_LANGUAGES.map((l) => <option key={l.value} value={l.value}>{T(l.key)}</option>)}
            </select>
          </div>
          {onOff(T('translateThis'), llmOn && translate, saveTranslateDefault, !llmOn)}
          {!llmOn && !aiPending && <div className="hint">{llmError ? T('aiCheckFailed', llmError) + (needsProxyNote(llmError, llmLocal) ? ' ' + T('proxyNote') : '') : T('aiUnavailable')}</div>}
          {llmOn && (
            <div className="pop-row">
              <span style={{ opacity: !translate ? .5 : 1 }}>{T('langOut')}</span>
              <select aria-label={T('langOut')} value={outLang} disabled={!translate}
                      onChange={(e) => saveLanguage({ out_lang: e.target.value })}>
                {[['en', 'English'], ['ja', '日本語'], ['zh-Hant', '繁體中文'], ['zh', '简体中文']].map(([v, lb]) => (
                  <option key={v} value={v}>{lb}</option>
                ))}
              </select>
            </div>
          )}
        </div>
      )}
      {open === 'sound' && (
        <div className="opt-pop" role="group" aria-label={T('recordThis')}>
          {onOff(T('recordThis'), record, setRecord, false, 'meeting-record-row')}
          {onOff(T('micEnabled'), mic, setMic)}
        </div>
      )}
      {drawer === 'people' && (
        <>
          <div className="drawer-backdrop" onClick={() => setDrawer(null)} />
          <div className="drawer">
            <div className="drawer-head">
              <span>{T('pickPeople')}</span>
              <button className="drawer-x" onClick={() => setDrawer(null)} aria-label={T('close')}><IcX size={15} /></button>
            </div>
            <div style={{ padding: '10px 12px 0', display: 'flex', gap: 8 }}>
              <input type="text" value={nameInput} placeholder={T('searchPeoplePh')} style={{ flex: 1 }} autoFocus
                     onChange={(e) => setNameInput(e.target.value)} />
            </div>
            <div className="drawer-body">
              {people.length === 0 && <div className="empty">{T('peopleEmpty')}</div>}
              {people.filter((p) => !nameInput.trim() || p.name.toLowerCase().includes(nameInput.trim().toLowerCase())).map((p) => {
                const on = chosen.includes(p.id)
                return (
                  <div key={p.id} className={'lib-pick-row' + (on ? ' on' : '')} title={memberTip(p)}
                       onClick={() => togglePerson(p.id)}>
                    <IcUsers size={13} /> <span className="n">{p.name}</span>
                    <span className="s">{p.has_voice ? '●' : '◌'}</span>
                    {on ? <span className="ok">✓</span> : null}
                  </div>
                )
              })}
            </div>
            <div className="drawer-foot pick-foot">
              <div className="pick-reg">
                <input type="text" value={newName} placeholder={T('secNew')} maxLength={30}
                       onChange={(e) => setNewName(e.target.value)}
                       onKeyDown={(e) => { if (e.key === 'Enter' && !isImeKey(e)) { e.preventDefault(); addPerson() } }} />
                <button className="primary" disabled={!newName.trim()} onClick={addPerson}>{T('registerBtn')}</button>
              </div>
            </div>
          </div>
        </>
      )}
      {drawer === 'lib' && (
        <>
          <div className="drawer-backdrop" onClick={() => setDrawer(null)} />
          <div className="drawer">
            <div className="drawer-head">
              <span>{T('importLib')}</span>
              <button className="drawer-x" onClick={() => setDrawer(null)} aria-label={T('close')}><IcX size={15} /></button>
            </div>
            <div style={{ padding: '10px 12px 0' }}>
              <input type="text" value={libQ} placeholder={T('libFilterPh')} style={{ width: '100%' }}
                     onChange={(e) => setLibQ(e.target.value)} />
            </div>
            <div className="drawer-body">
              {lib.length === 0 && <div className="empty">{T('libEmpty')}</div>}
              {lib.filter((c) => !libQ.trim() || c.name.toLowerCase().includes(libQ.trim().toLowerCase())).map((c) => {
                const on = selected.some((x) => x.id === c.id)
                return (
                  <div key={c.id} className={'lib-pick-row' + (on ? ' on' : '')}
                       onClick={() => on ? rmSel(c.id) : addSel(c)}>
                    <IcDoc size={13} /> <span className="n">{c.name}</span>
                    <span className="s">{c.type}</span>
                    {on ? <span className="ok">✓</span> : null}
                  </div>
                )
              })}
            </div>
          </div>
        </>
      )}
    </div>
  )
}
