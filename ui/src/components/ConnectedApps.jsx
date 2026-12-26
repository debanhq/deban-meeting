// The connected app in Settings: disconnecting it, and letting it ask again after
// it was refused. Absent for someone who has never used one.
import { useCallback, useEffect, useState } from 'react'
import { api, post } from '../api.js'
import { getUiLang } from '../i18n.js'
import { connectorText } from '../connectorStrings.js'
import { modal } from './Modal.jsx'

const CT = (key, ...args) => connectorText(getUiLang(), key, ...args)

export default function ConnectedApps() {
  const [state, setState] = useState(null)

  const refresh = useCallback(async () => {
    const value = await api('/connector/state', { quiet: true })
    if (value) setState(value)
  }, [])
  useEffect(() => {
    void refresh()
    const changed = () => { void refresh() }
    window.addEventListener('deban-connector', changed)
    return () => window.removeEventListener('deban-connector', changed)
  }, [refresh])

  if (!state || (!state.connection && !state.stopped && !state.unsaved && !state.port_busy)) return null
  const revoke = async () => {
    if (!await modal.confirm({ title: CT('conRevoke'), message: CT('conRevokeAsk'), danger: true, okText: CT('conRevoke') })) return
    await post('/connector/disconnect', {})
    await refresh()
  }
  const askAgain = async () => {
    await post('/connector/ask-again', {})
    await refresh()
  }
  const c = state.connection
  return (
    <div className="card set-card" data-setting="connected-apps">
      <h3>{CT('conApps')}</h3>
      {c ? <div className="toggle-row">
        <span>{CT('conAppName')} · {CT('conSince', new Date(c.created_at * 1000).toLocaleDateString(getUiLang()))}</span>
        <button onClick={revoke}>{CT('conRevoke')}</button>
      </div> : <div className="hint">{CT('conNone')}</div>}
      {state.unsaved && <>
        <div className="hint" role="alert" data-notice="revoke-unsaved">{CT('conRevokeUnsaved')}</div>
        <div className="toggle-row"><button onClick={revoke}>{CT('conRevoke')}</button></div>
      </>}
      {state.port_busy && <div className="hint" role="alert" data-notice="port-busy">{CT('conPortBusy')}</div>}
      {state.stopped && <>
        <div className="hint">{CT('conStopped')}</div>
        <div className="toggle-row"><button onClick={askAgain}>{CT('conResume')}</button></div>
      </>}
    </div>
  )
}
