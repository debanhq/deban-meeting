// The questions a connected app raises. Beside <App/>, not inside it, so they
// also appear over the first-run page. For someone with no connected app this
// draws nothing.
//
// Unlike a dialog of Deban's own it is a card in a corner with nothing dimmed
// behind it: a click meant for something else lands there, and a dialog of
// Deban's own stays on top. Its buttons do nothing for a moment after it can
// first be seen, and the one in front is "don't allow".
import { Fragment, useCallback, useEffect, useRef, useState } from 'react'
import { api, post } from '../api.js'
import { T, getUiLang } from '../i18n.js'
import { isImeKey } from '../keyboard.js'
import { answerPair, answerStart } from '../connectorFlow.js'
import { connectorText } from '../connectorStrings.js'

const CT = (key, ...args) => connectorText(getUiLang(), key, ...args)

const ARM_MS = 1000

function words(kind, data) {
  if (kind === 'connector-pair') {
    return { title: CT('conPairTitle'), body: [CT('conPairBody'), CT('conPairAllows'), CT('conPairWarn')], code: data.code, no: CT('conDeny'), ok: CT('conAllow') }
  }
  if (kind === 'connector-start') {
    return { title: T('consentRecTitle'), body: [T('consentRecBody'), CT('conStartNote')], no: CT('conDeny'), ok: T('consentRecOk'), stop: CT('conDenyStop') }
  }
  if (kind === 'voiceprint') {
    return { title: T('consentVpTitle'), body: [T('consentVpBody'), T('consentVpChoice'), T('consentVpDelete', T('settings'), T('setTabData'), T('trash'))], no: T('consentVpNo'), ok: T('consentVpOk') }
  }
  if (kind === 'taken') return { title: CT('conCompetingTitle'), body: [CT('conTaken')], ok: CT('conCompetingOk') }
  return { title: T('consentAiTitle'), body: [T('consentAiBody', data.name), T('consentAiAlso')], no: T('consentAiNo'), ok: T('consentAiOk') }
}

export default function ConnectorHost() {
  const [dialog, setDialog] = useState(null)
  const open = useRef(null)     // the dialog's resolve
  const handling = useRef(null) // the request being asked about
  const told = useRef(false)    // that a request was taken by another program
  const safe = useRef(null)
  const [armedFor, setArmedFor] = useState(null)  // the dialog whose buttons work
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
    const current = state.start?.id || state.pair?.id || null
    if (handling.current) {
      // Run out, withdrawn or gone: take the question away. No answer is sent.
      if (![state.start?.id, state.pair?.id].includes(handling.current)) { handling.current = 'gone'; close(null) }
      return
    }
    if (state.notice !== 'taken') told.current = false
    const ask = (kind, data) => new Promise((resolve) => {
      if (handling.current === 'gone') return resolve(null)
      open.current = resolve
      setDialog({ kind, data })
    })
    if (!current) {
      if (state.notice === 'taken' && !told.current && !open.current) { told.current = true; await ask('taken') }
      return
    }
    handling.current = current
    const io = {
      api, ask,
      // A question that went away is not answered with no on the next one's behalf.
      post: (path, body) => handling.current === 'gone' ? null : post(path, body, { quiet: true }),
    }
    try {
      if (state.start) await answerStart(io, state.start.id)
      else await answerPair(io, state.pair)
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

  // Counted from when it can be seen, and again when the window comes forward.
  useEffect(() => {
    if (!dialog) return
    let timer
    const wait = () => {
      clearTimeout(timer)
      setArmedFor(null)
      if (document.visibilityState === 'visible') timer = setTimeout(() => setArmedFor(dialog), ARM_MS)
    }
    wait()
    window.addEventListener('focus', wait)
    document.addEventListener('visibilitychange', wait)
    return () => {
      clearTimeout(timer)
      window.removeEventListener('focus', wait)
      document.removeEventListener('visibilitychange', wait)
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
    <div className="connector-card" role="dialog" aria-labelledby="connector-title" data-consent={dialog.kind} data-armed={armed} onKeyDown={escape}>
      {/* At pairing, and when one failed, nothing shows that it was the plugin that asked. */}
      <div className="connector-from">{CT(['connector-pair', 'taken'].includes(dialog.kind) ? 'conPairFrom' : 'conAppName')}</div>
      <div className="m-title" id="connector-title">{w.title}</div>
      {w.body.map((text, i) => (
        <Fragment key={i}>
          <p className={i ? 'consent-more' : 'consent-main'}>{text}</p>
          {/* The number right under the sentence that asks to compare it. */}
          {i === 0 && w.code && <p className="connector-code">{w.code}</p>}
        </Fragment>
      ))}
      <div className="connector-btns">
        {w.no && <button className="primary" ref={safe} disabled={!armed} onClick={() => close({ ok: false })}>{w.no}</button>}
        <button className={w.no ? 'answer-yes' : 'primary answer-yes'} disabled={!armed} onClick={() => close({ ok: true })}>{w.ok}</button>
        {w.stop && <button className="ghost answer-stop" disabled={!armed} onClick={() => close({ ok: false, disconnect: true })}>{w.stop}</button>}
      </div>
    </div>
  )
}
