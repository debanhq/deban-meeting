import { useEffect, useRef, useState } from 'react'
import { T, getUiLang } from '../i18n.js'
import { appName } from '../appName.js'
import { connectorText } from '../connectorStrings.js'
import { modelFailedKey } from '../liveStatus.js'
import { api, post } from '../api.js'
import { IcDownload, IcMic, IcVolume } from './Icons.jsx'

// The first run: an icon, a name and a switch for each thing needed. What is recorded is
// written in the README; words appear here only when something was refused or failed.
export default function DesktopOnboarding({ onDone }) {
  const [perm, setPerm] = useState(null)
  const [models, setModels] = useState(null)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState(false)
  const [screenRequested, setScreenRequested] = useState(false)
  const [micSettingsOpened, setMicSettingsOpened] = useState(false)
  const permissionActive = useRef(false)
  const permissionReturnedAt = useRef(0)
  const finishArmedAt = useRef(0)
  const bridge = window.webkit?.messageHandlers?.debanPermissions

  useEffect(() => {
    const refresh = async () => {
      try {
        const value = bridge ? await bridge.postMessage('status') : await api('/desktop/permissions', { quiet: true })
        if (value) setPerm(value)
      } catch { setError(true) }
    }
    const refreshModels = () => api('/models/status', { quiet: true }).then(value => { if (value) setModels(value) })
    refresh(); refreshModels()
    const permissionTimer = setInterval(refresh, 3000)
    const modelTimer = setInterval(refreshModels, 1000)
    return () => { clearInterval(permissionTimer); clearInterval(modelTimer) }
  }, [])

  const request = async kind => {
    permissionActive.current = true; setBusy(kind); setError(false)
    if (kind === 'screen') setScreenRequested(true)
    try {
      const value = bridge ? await bridge.postMessage(kind) : await post('/desktop/permissions', { kind }, { quiet: true })
      if (value?.settingsOpened) setMicSettingsOpened(true)
      if (value) setPerm(value); else setError(true)
    } catch { setError(true) }
    finally { permissionReturnedAt.current = Date.now(); permissionActive.current = false; setBusy('') }
  }
  const armFinish = e => {
    if (e.type === 'keydown' && e.key !== 'Enter' && e.key !== ' ') return
    finishArmedAt.current = Date.now()
  }
  const finish = async () => {
    const now = Date.now()
    if (now - finishArmedAt.current >= 1200 || permissionActive.current || now - permissionReturnedAt.current < 2500) return
    finishArmedAt.current = 0
    if (bridge) await bridge.postMessage('onboardingDone').catch(() => {})
    onDone()
  }
  const screenRelevant = perm && perm.screen !== null
  const screenOk = !!perm?.screen
  const computerRelevant = perm && perm.computer !== undefined  // the Mac app, taking system audio alone
  const computerOk = perm?.computer === true
  const micOk = !!perm?.mic
  const micRefused = !micOk && !!(perm?.micDenied || micSettingsOpened)
  const readyValues = Object.values(models?.ready || {})
  // Files that will not load are all there too: "ready" alone would tick the step and hide why.
  const modelOk = !!models?.pipeline_ready && readyValues.length > 0 && readyValues.every(Boolean)
  // Everything is there: the sound of the computer, the microphone and the speech model.
  const allOk = !!perm && (!screenRelevant || screenOk) && (!computerRelevant || computerOk) && micOk && modelOk
  const pct = models?.total ? Math.min(100, Math.round(models.done / models.total * 100)) : null
  const mb = n => Math.round((n || 0) / 1e6)
  const modelFailed = models?.asr_error ? T(modelFailedKey(models.asr_error_reason)) : models?.error ? T('obModelErr') : ''
  const openSettings = action => <button disabled={!!busy} onClick={action}>{T('desktopOpenSettings')}</button>
  return <div className="onboard"><div className="ob-card">
    <div className="ob-head"><div className="mark"><img src="/icon-mark.png" alt="Deban" /></div>
      <div className="ob-title">{appName()}</div>
    </div>
    {screenRelevant && <Row icon={IcVolume} name={T('desktopScreen')} ok={screenOk}
        action={<Switch name={T('desktopScreen')} busy={busy === 'screen'} disabled={!!busy} onClick={() => request('screen')} />}>
      {screenRequested && !busy && <div className="ob-refused" role="status"><span>{T('desktopScreenRequested')}</span>
        {openSettings(() => request(bridge ? 'screenSettings' : 'screen'))}</div>}
    </Row>}
    {computerRelevant && <Row icon={IcVolume} name={T('desktopComputer')} ok={computerOk}
        action={<Switch name={T('desktopComputer')} busy={busy === 'computer'} disabled={!!busy} onClick={() => request('computer')} />}>
      {perm.computer === false && <div className="ob-refused" role="status"><span>{T('desktopComputerDenied')}</span>
        {openSettings(() => request('screenSettings'))}</div>}
    </Row>}
    <Row icon={IcMic} name={T('desktopMic')} tag={T('obOptional')} ok={micOk}
        action={<Switch name={T('desktopMic')} busy={busy === 'mic'} disabled={!!busy || !perm}
          onClick={() => request(bridge && perm?.micDenied ? 'micSettings' : 'mic')} />}>
      {micRefused && <div className="ob-refused" role="status"><span>{T(bridge ? 'obMicDenied' : 'desktopWindowsMicSettings')}</span>
        {openSettings(() => request(bridge ? 'micSettings' : 'mic'))}</div>}
    </Row>
    <Row icon={IcDownload} name={T('obModel')} ok={modelOk}
        tag={!modelOk && models?.size ? T('obSize', mb(models.size)) : ''}
        action={!models?.waiting && !modelFailed && <div className={'ob-bar' + (pct === null ? ' idle' : '')} role="progressbar"
          aria-label={T('obModel')} aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct ?? undefined}
          title={pct === null ? T('obModelWait') : `${mb(models.done)} / ${mb(models.total)} MB`}>
          <div className="ob-bar-in" style={pct === null ? undefined : { width: `${pct}%` }} />
        </div>}>
      {models?.waiting && <div className="ob-refused" role="status"><span>{connectorText(getUiLang(), 'conModelWait')}</span>
        <button onClick={() => post('/models/prepare', {})}>{connectorText(getUiLang(), 'conModelFetch')}</button></div>}
      {!models?.waiting && modelFailed && <div className="ob-refused" role="alert"><span>{modelFailed}</span>
        <button onClick={() => post('/models/prepare', {})}>{T('fatalRetry')}</button></div>}
    </Row>
    {error && <p role="alert">{T('desktopPermissionError')}</p>}
    <div className="ob-foot">
      <button className={allOk ? 'primary' : 'ghost'} onPointerDown={armFinish} onKeyDown={armFinish} onClick={finish}>{allOk ? T('obStart') : T('obLater')}</button>
    </div>
  </div></div>
}

function Switch({ name, busy, disabled, onClick }) {
  return <button type="button" role="switch" aria-checked="false" aria-label={name} aria-busy={busy}
    title={busy ? T('obWaiting') : name} className="ob-switch" disabled={disabled} onClick={onClick}><span /></button>
}

function Row({ icon: Icon, name, tag, ok, action, children }) {
  return <div className={'ob-step' + (ok ? ' ok' : '')}>
    <span className="ob-ic" aria-hidden="true"><Icon size={18} /></span>
    <div className="ob-body">
      <div className="ob-line">
        <div className="ob-t">{name}{tag && <span className="ob-opt">{tag}</span>}</div>
        {ok ? <span className="ob-check" role="img" aria-label={T('desktopGranted')} title={T('desktopGranted')}>✓</span> : action}
      </div>
      {!ok && children}
    </div>
  </div>
}
