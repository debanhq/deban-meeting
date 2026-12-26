// The questions a connected app raises, shown over whatever the window is
// showing. Beside <App/>, not inside it, so they also appear over the first-run
// page. For someone with no connected app this draws nothing.
import { Fragment, useCallback, useEffect, useRef, useState } from 'react'
import { api, post } from '../api.js'
import { T, getUiLang } from '../i18n.js'
import { isImeKey } from '../keyboard.js'
import { answerPair, answerStart } from '../connectorFlow.js'
import { connectorText } from '../connectorStrings.js'

const CT = (key, ...args) => connectorText(getUiLang(), key, ...args)

function words(kind, data) {
  if (kind === 'connector-pair') {
    return { title: CT('conPairTitle'), body: [CT('conPairBody'), CT('conPairAllows'), CT('conPairWarn')], code: data.code, no: CT('conDeny'), ok: CT('conAllow') }
  }
  if (kind === 'connector-start') {
    return { title: T('consentRecTitle'), body: [T('consentRecBody'), CT('conStartNote')], no: T('cancel'), ok: T('consentRecOk') }
  }
  if (kind === 'voiceprint') {
    return { title: T('consentVpTitle'), body: [T('consentVpBody'), T('consentVpChoice'), T('consentVpDelete', T('settings'), T('setTabData'), T('trash'))], no: T('consentVpNo'), ok: T('consentVpOk') }
  }
  if (kind === 'competing') return { title: CT('conCompetingTitle'), body: [CT('conCompeting')], ok: CT('conCompetingOk') }
  return { title: T('consentAiTitle'), body: [T('consentAiBody', data.name), T('consentAiAlso')], no: T('consentAiNo'), ok: T('consentAiOk') }
}

export default function ConnectorHost() {
  const [dialog, setDialog] = useState(null)
  const open = useRef(null)     // the dialog's resolve
  const handling = useRef(null) // the request being asked about
  const told = useRef(false)    // that two requests collided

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
    if (state.notice !== 'competing') told.current = false
    const ask = (kind, data) => new Promise((resolve) => {
      if (handling.current === 'gone') return resolve(null)
      open.current = resolve
      setDialog({ kind, data })
    })
    if (!current) {
      if (state.notice === 'competing' && !told.current && !open.current) { told.current = true; await ask('competing') }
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
    const escape = (e) => { if (e.key === 'Escape' && !isImeKey(e)) { e.stopPropagation(); close(null) } }
    window.addEventListener('keydown', escape, true)
    return () => { clearInterval(timer); window.removeEventListener('keydown', escape, true) }
  }, [dialog, refresh, close])

  if (!dialog) return null
  const w = words(dialog.kind, dialog.data)
  // As for other consents: no Enter shortcut, the first focus on the safe button.
  return (
    <>
      <div className="iv-backdrop" style={{ zIndex: 140 }} onClick={() => close(null)} />
      {/* In a small window it moves up to fit, and its buttons stay in sight however small. */}
      <div className="modal consent-dialog" style={{ zIndex: 141, top: 'max(8px, min(14vh, calc(100vh - 480px)))', maxHeight: 'calc(100vh - 16px)' }} role="dialog" aria-modal="true" aria-labelledby="connector-title" data-consent={dialog.kind}>
        <div className="m-title" id="connector-title">{w.title}</div>
        {w.body.map((text, i) => (
          <Fragment key={i}>
            <p className={i ? 'consent-more' : 'consent-main'}>{text}</p>
            {/* The number right under the sentence that asks to compare it. */}
            {i === 0 && w.code && <p className="connector-code" style={{ fontSize: 26, fontWeight: 750, letterSpacing: 6, textAlign: 'center', margin: '2px 0 8px', lineHeight: 1.3 }}>{w.code}</p>}
          </Fragment>
        ))}
        <div className="m-btns" style={{ position: 'sticky', bottom: -22, background: 'var(--surface)', margin: '10px -24px -22px', padding: '6px 24px 22px', flexShrink: 0 }}>
          {w.no && <button className="ghost" autoFocus key={dialog.kind} onClick={() => close({ ok: false })}>{w.no}</button>}
          <button className="primary" onClick={() => close({ ok: true })}>{w.ok}</button>
        </div>
      </div>
    </>
  )
}
