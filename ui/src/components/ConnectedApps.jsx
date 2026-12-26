// The list of connected apps in Settings, with revoking and the code for pairing
// by hand. Absent for someone who has never used one.
import { useCallback, useEffect, useState } from 'react'
import { api, post, del } from '../api.js'
import { getUiLang } from '../i18n.js'
import { connectorText } from '../connectorStrings.js'
import { modal } from './Modal.jsx'

const CT = (key, ...args) => connectorText(getUiLang(), key, ...args)

export default function ConnectedApps() {
  const [state, setState] = useState(null)
  const [copied, setCopied] = useState(false)
  const [now, setNow] = useState(Date.now())
  const [code, setCode] = useState(null)

  const refresh = useCallback(async () => {
    const value = await api('/connector/state', { quiet: true })
    if (value) setState(value)
    if (value && !value.manual) setCode(null)
  }, [])
  useEffect(() => {
    void refresh()
    const changed = () => { void refresh() }
    window.addEventListener('deban-connector', changed)
    return () => window.removeEventListener('deban-connector', changed)
  }, [refresh])
  useEffect(() => {
    if (!code) return
    const timer = setInterval(() => { setNow(Date.now()); if (Date.now() > code.until) setCode(null) }, 1000)
    return () => clearInterval(timer)
  }, [code])

  if (!state || (!state.open && !state.connections.length)) return null
  const revoke = async (id) => {
    if (!await modal.confirm({ title: CT('conRevoke'), message: CT('conRevokeAsk'), danger: true, okText: CT('conRevoke') })) return
    await del(`/connector/connections/${id}`)
    await refresh()
  }
  const useCode = async () => {
    const value = await post('/connector/manual-code', {})
    if (value) { setCopied(false); setNow(Date.now()); setCode({ text: value.code, until: Date.now() + value.expires_in * 1000 }) }
  }
  const copy = () => navigator.clipboard?.writeText(code.text).then(() => setCopied(true), () => {})
  return (
    <div className="card set-card" data-setting="connected-apps">
      <h3>{CT('conApps')}</h3>
      {state.connections.length === 0 && <div className="hint">{CT('conNone')}</div>}
      {state.connections.map((c) => (
        <div className="toggle-row" key={c.id}>
          <span>{CT('conAppName')} · {CT('conSince', new Date(c.created_at * 1000).toLocaleDateString(getUiLang()))}</span>
          <button onClick={() => revoke(c.id)}>{CT('conRevoke')}</button>
        </div>
      ))}
      {state.open && !code && <div className="toggle-row"><button onClick={useCode}>{CT('conUseCode')}</button></div>}
      {code && <>
        <div className="hint">{CT('conCodeHint', Math.max(0, Math.round((code.until - now) / 1000)))}</div>
        <div className="toggle-row">
          <code style={{ userSelect: 'all', overflowWrap: 'anywhere' }}>{code.text}</code>
          <button onClick={copy}>{copied ? CT('conCopied') : CT('conCopy')}</button>
        </div>
      </>}
    </div>
  )
}
