// The questions a connected app raises, and those raised when it has gone. Beside <App/>, not inside it, so they
// also appear over the first-run page. For someone with no connected app this
// draws nothing.
//
// Unlike a dialog of Deban's own it is a card in a corner with nothing dimmed
// behind it: a click meant for something else lands there, and a dialog of
// Deban's own stays on top. Its buttons work only once it has been in plain
// sight, in the window in front, for a moment; whatever covers it or takes the
// front starts that moment again. The button in front is "don't allow".
import { Fragment, useCallback, useEffect, useRef, useState } from 'react'
import { api, post } from '../api.js'
import { T, getUiLang } from '../i18n.js'
import { isImeKey } from '../keyboard.js'
import { answerAway, answerPair, answerStart, answerStill, leftBehind } from '../connectorFlow.js'
import { answerSoundQuestions, macBridge } from '../macShell.js'
import { connectorText } from '../connectorStrings.js'
import { MEETING_LANGUAGES } from '../consentFlow.js'
import { LanguagePick } from './Modal.jsx'

const CT = (key, ...args) => connectorText(getUiLang(), key, ...args)

const ARM_MS = 1000
const NOTICES = ['taken', 'not_saved', 'revoke_unsaved', 'unattended_ended', 'recording_waiting']
const asked = (state) => [state.start?.id, state.pair?.id, state.still?.id, state.away?.id]

// Whether anything of Deban's own lies over the card: its corners and its buttons.
function covered(card) {
  if (!card) return true
  const box = card.getBoundingClientRect()
  const points = [[box.left + 14, box.top + 14], [box.right - 14, box.top + 14], [box.left + 14, box.bottom - 14], [box.right - 14, box.bottom - 14]]
  for (const button of card.querySelectorAll('button')) {
    const b = button.getBoundingClientRect()
    points.push([b.left + b.width / 2, b.top + b.height / 2])
  }
  return points.some(([x, y]) => !card.contains(document.elementFromPoint(x, y)))
}

function words(kind, data) {
  if (kind === 'connector-pair') {
    // The plugin's own copy also lets it read the meetings it started before.
    const allows = CT(data.own ? 'conPairAllowsOwn' : 'conPairAllows')
    return { title: CT('conPairTitle'), body: [CT('conPairBody'), ...(data.replaces ? [CT('conPairReplaces'), allows] : [allows, CT('conPairWarn')])], code: data.code, no: CT('conDeny'), ok: CT('conAllow') }
  }
  if (kind === 'connector-start') {
    const languages = data?.language && {
      label: T('langSrc'), selected: data.language.selected,
      options: MEETING_LANGUAGES.map((l) => ({ value: l.value, label: T(l.key) })),
    }
    return { title: T('consentRecTitle'), body: [CT('conStartNote')], languages, no: CT('conDeny'), ok: T('consentRecOk'), stop: CT('conDenyStop') }
  }
  if (kind === 'voiceprint') {
    return { title: T('consentVpTitle'), body: [T('consentVpBody'), ...(data?.download ? [T('consentVpDownload')] : []), T('consentVpChoice'), T('consentVpDelete', T('settings'), T('setTabData'), T('trash'))], no: T('consentVpNo'), ok: T('consentVpOk') }
  }
  if (kind === 'connector-still') {
    const said = leftBehind(kind, data)
    return { title: CT(said.title), body: [CT(said.body, data.minutes)], no: CT('conStillGo'), ok: CT('conStillEnd') }
  }
  if (kind === 'connector-away') {
    const said = leftBehind(kind, data)
    return { title: CT(said.title), body: [CT(said.body)], no: CT('conCompetingOk'), ok: CT('conStillEnd') }
  }
  if (kind === 'recording_waiting') return { title: CT('conWaitTitle'), body: [CT('conWaitBody')], ok: CT('conCompetingOk') }
  if (kind === 'unattended_ended') {
    const said = leftBehind(kind, data)
    return { title: CT(said.title), body: [CT(said.body)], ok: CT('conCompetingOk') }
  }
  if (kind === 'taken') return { title: CT('conCompetingTitle'), body: [CT('conTaken')], ok: CT('conCompetingOk') }
  if (kind === 'not_saved') return { title: CT('conCompetingTitle'), body: [CT('conNotSaved')], ok: CT('conCompetingOk') }
  if (kind === 'revoke_unsaved') return { title: CT('conUnsavedTitle'), body: [CT('conRevokeUnsaved')], ok: CT('conCompetingOk') }
  return { title: T('consentAiTitle'), body: [T('consentAiBody', data.name), T('consentAiAlso')], no: T('consentAiNo'), ok: T('consentAiOk') }
}

export default function ConnectorHost() {
  const [dialog, setDialog] = useState(null)
  const open = useRef(null)     // the dialog's resolve
  const handling = useRef(null) // the request being asked about
  const told = useRef('')       // the notice already shown
  const card = useRef(null)
  const safe = useRef(null)
  const [armedFor, setArmedFor] = useState(null)  // the dialog whose buttons work
  const [picked, setPicked] = useState('')  // the meeting's language, where the card asks for it
  const armed = !!dialog && armedFor === dialog

  const close = useCallback((answer) => {
    const resolve = open.current
    open.current = null
    setDialog(null)
    resolve?.(answer)
  }, [])

  const refresh = useCallback(async () => {
    const state = await api('/connector/state', { quiet: true })
    if (!state) return
    const current = asked(state).find(Boolean) || null
    if (handling.current) {
      // Run out, withdrawn or gone: take the question away. No answer is sent.
      if (!asked(state).includes(handling.current)) { handling.current = 'gone'; close(null) }
      // The recording stopped, or not, under a card that is up: its words follow.
      const off = (state.still || state.away)?.off
      setDialog((up) => up?.data && off !== undefined && up.data.off !== off ? { ...up, data: { ...up.data, off } } : up)
      return
    }
    if (state.notice !== told.current) told.current = ''
    const ask = (kind, data) => new Promise((resolve) => {
      if (handling.current === 'gone') return resolve(null)
      open.current = resolve
      setPicked(data?.language?.selected || '')
      // What the card about a meeting already ended is to know of it comes with the notice.
      setDialog({ kind, data: kind === 'unattended_ended' ? { off: !!state.ended_off } : data })
    })
    if (!current) {
      if (NOTICES.includes(state.notice) && !told.current && !open.current) {
        told.current = state.notice
        if (await ask(state.notice)) void post('/connector/notice-seen', {}, { quiet: true })
      }
      return
    }
    handling.current = current
    // About a meeting that is running: its page, with the End button, is what lies behind the card.
    if (current === state.away?.id || current === state.still?.id) window.dispatchEvent(new Event('deban-meeting-behind'))
    const io = {
      api, ask,
      prepare: async (id) => {
        if (!macBridge()) return
        await post(`/connector/start/${id}/hold`, {}, { quiet: true })  // the request waits with us
        const cfg = await api('/settings', { quiet: true })
        await answerSoundQuestions(cfg?.mic_enabled !== false,
          (on) => window.dispatchEvent(new CustomEvent('deban-asking-sound', { detail: on })))
      },
      // A question that went away is not answered with no on the next one's behalf.
      post: (path, body) => handling.current === 'gone' ? null : post(path, body, { quiet: true }),
    }
    try {
      if (state.start) await answerStart(io, state.start.id, state.start.meeting_language)
      else if (state.pair) await answerPair(io, state.pair)
      else if (state.still) await answerStill(io, state.still)
      else await answerAway(io, state.away)
    } finally {
      handling.current = null
      void refresh()
    }
  }, [close])

  useEffect(() => {
    void refresh()
    const changed = () => { void refresh() }
    const closed = () => {
      // The window was closed: whatever was being asked is answered with no.
      handling.current && (handling.current = 'gone')
      close(null)
      void post('/connector/window-closed', {}, { quiet: true })
    }
    window.addEventListener('deban-connector', changed)
    window.addEventListener('deban-window-closed', closed)
    window.addEventListener('focus', changed)
    document.addEventListener('visibilitychange', changed)
    return () => {
      window.removeEventListener('deban-connector', changed)
      window.removeEventListener('deban-window-closed', closed)
      window.removeEventListener('focus', changed)
      document.removeEventListener('visibilitychange', changed)
    }
  }, [refresh, close])

  useEffect(() => {
    if (!dialog) return
    const timer = setInterval(() => { void refresh() }, 2000)  // notices running out
    return () => clearInterval(timer)
  }, [dialog, refresh])

  // Counted only while it can be seen whole in the window in front. A press
  // anywhere else starts again, so that the second of a double click that closed
  // something over the card finds its buttons still off.
  useEffect(() => {
    if (!dialog) return
    let since = null
    const again = () => { since = null; setArmedFor(null) }
    const look = () => {
      if (document.visibilityState !== 'visible' || !document.hasFocus() || covered(card.current)) return again()
      since ??= performance.now()
      if (performance.now() - since >= ARM_MS) setArmedFor(dialog)
    }
    const elsewhere = (e) => { if (!card.current?.contains(e.target)) again() }
    again()
    const timer = setInterval(look, 100)
    window.addEventListener('blur', again)
    window.addEventListener('pointerdown', elsewhere, true)
    return () => {
      clearInterval(timer)
      window.removeEventListener('blur', again)
      window.removeEventListener('pointerdown', elsewhere, true)
    }
  }, [dialog])

  // The keyboard goes to the safe button, unless it is being used elsewhere.
  useEffect(() => {
    if (armed && (!document.activeElement || document.activeElement === document.body)) safe.current?.focus()
  }, [armed])

  if (!dialog) return null
  const w = words(dialog.kind, dialog.data)
  const escape = (e) => {
    if (e.key !== 'Escape' || isImeKey(e)) return
    e.stopPropagation()
    if (armed) close({ ok: false })
  }
  return (
    <div className="connector-card" ref={card} role="dialog" aria-labelledby="connector-title" data-consent={dialog.kind} data-armed={armed} onKeyDown={escape}>
      {/* At pairing, and when one failed, nothing shows that it was the plugin that asked. */}
      <div className="connector-from">{CT(['connector-pair', 'taken', 'not_saved'].includes(dialog.kind) ? 'conPairFrom' : 'conAppName')}</div>
      <div className="m-title" id="connector-title">{w.title}</div>
      {w.body.map((text, i) => (
        <Fragment key={i}>
          <p className={i ? 'consent-more' : 'consent-main'}>{text}</p>
          {/* The number right under the sentence that asks to compare it. */}
          {i === 0 && w.code && <p className="connector-code">{w.code}</p>}
        </Fragment>
      ))}
      {w.languages && <LanguagePick {...w.languages} picked={picked} onPick={setPicked} disabled={!armed} />}
      <div className="connector-btns">
        {w.no && <button className="primary" ref={safe} disabled={!armed} onClick={() => close({ ok: false })}>{w.no}</button>}
        <button className={w.no ? 'answer-yes' : 'primary answer-yes'} disabled={!armed || (!!w.languages && !picked)}
                onClick={() => close({ ok: true, language: picked })}>{w.ok}</button>
        {w.stop && <button className="ghost answer-stop" disabled={!armed} onClick={() => close({ ok: false, disconnect: true })}>{w.stop}</button>}
      </div>
    </div>
  )
}
