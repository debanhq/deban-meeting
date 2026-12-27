import { useEffect, useRef, useState } from 'react'
import { api, del, post, put } from '../api.js'
import { T } from '../i18n.js'
import { aiNotice } from '../consent.js'
import { needsProxyNote, isLocalAddress } from '../liveStatus.js'

const PROVIDERS = {
  openai: ['OpenAI', 'gpt-5.4-mini'],
  anthropic: ['Anthropic', 'claude-haiku-5-5'],
  gemini: ['Google Gemini', 'gemini-4-hydrogen'],
  grok: ['Grok (xAI)', 'grok-4.7'],
  kimi: ['Kimi (Moonshot AI)', 'kimi-k3'],
  kimi_cn: ['Kimi (Moonshot AI China)', 'kimi-k3'],
  deepseek: ['DeepSeek', 'deepseek-flash'],
  openrouter: ['OpenRouter', ''],
  opencode_chat: ['OpenCode Zen — Chat Completions', 'kimi-k2.5'],
  opencode_responses: ['OpenCode Zen — Responses', 'gpt-5.4-mini'],
  opencode_messages: ['OpenCode Zen — Messages', 'claude-sonnet-5'],
  compatible: ['OpenAI-compatible', ''],
}
const initial = { provider: 'openai', model: PROVIDERS.openai[1], base_url: '', api_key: '' }

export default function AISettings({ live, toSwitch }) {
  const [stored, setStored] = useState(null)
  const [draft, setDraft] = useState(initial)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState(null)
  const [usual, setUsual] = useState(false)  // where the switch stands until it is set by hand
  const lessSwitch = useRef(null)
  const compatible = draft.provider === 'compatible'

  useEffect(() => {
    if (!compatible || draft.chose) return
    let current = true
    api(`/ai/less-thinking?${new URLSearchParams({ base_url: draft.base_url })}`, { quiet: true })
      .then((answer) => { if (current && answer && !answer.error) setUsual(!!answer.on) })
    return () => { current = false }
  }, [compatible, draft.base_url, draft.chose, stored])
  useEffect(() => {  // sent here by a notice about thinking: go to the switch
    if (!toSwitch || !lessSwitch.current) return
    lessSwitch.current.scrollIntoView({ block: 'center' })
    lessSwitch.current.focus()
  }, [toSwitch, live, stored?.provider, compatible])

  useEffect(() => {
    api('/ai/connection').then((connection) => {
      if (!connection) return
      setStored(connection)
      if (connection.configured) setDraft({ ...connection, api_key: '' })
    })
  }, [])

  const set = (patch) => {
    setDraft((form) => ({ ...form, ...patch }))
    setMessage(null)
  }
  const sameEndpoint = stored?.provider === draft.provider && (
    draft.provider !== 'compatible' || stored.base_url === draft.base_url.trim().replace(/\/+$/, '')
  )
  // During a meeting the connection is locked, but this one switch can still be set.
  const switchNow = async (on) => {
    setBusy(true)
    setMessage(null)
    try {
      const response = await post('/ai/less-thinking', { on })  // checks the connection again if it was not in use
      if (!response || response.error) { setMessage({ text: T('aiError', response?.error || ''), error: true }); return }
      setStored(response)
      setDraft({ ...response, api_key: '' })
      if (response.available) setMessage({ text: T('settingsSaved') })
      else setMessage({ text: response.check_error ? T('aiCheckFailed', response.check_error) : T('aiNoticePending'), error: true })
    } finally {
      setBusy(false)
    }
  }
  const act = async (action) => {
    setBusy(true)
    try {
      const request = { provider: draft.provider, model: draft.model, base_url: draft.base_url, api_key: draft.api_key,
        less_thinking: compatible && draft.chose ? !!draft.less_thinking : undefined }  // only what was set by hand
      if (action === 'save' || action === 'test') { // both send a request
        const where = new URLSearchParams({ provider: draft.provider, base_url: draft.base_url })
        const service = await api(`/consent/ai?${where}`)
        if (!service) return
        if (service.pending && !await aiNotice({ ...service, provider: draft.provider, base_url: draft.base_url })) return
      }
      const response = action === 'test' ? await post('/ai/test', request)
        : action === 'save' ? await put('/ai/connection', request)
          : await del('/ai/connection')
      if (!response || response.error) {
        const code = response?.error || ''
        const translated = T('aiError_' + code)
        const text = translated === 'aiError_' + code ? T('aiError', code) : translated
        setMessage({ text: needsProxyNote(code, isLocalAddress(draft.provider, draft.base_url)) ? text + ' ' + T('proxyNote') : text, error: true })
        return
      }
      if (action === 'test') setStored(await api('/ai/connection') || stored) // the test may have cleared the saved one's failure
      else {
        setStored(response)
        setDraft(response.configured ? { ...response, api_key: '' } : initial)
      }
      setMessage({ text: T(action === 'test' ? 'aiTestOK' : action === 'clear' ? 'aiCleared' : 'settingsSaved') })
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card set-card ai-settings">
      <h3>{T('aiConnection')}{message && <span className={'ai-status ' + (message.error ? 'error' : 'success')} role="status">{message.text}</span>}</h3>
      <p className="hint">{T('aiDataNote')}</p>
      <p className="hint">{T('aiSlowHint')}</p>
      {stored?.check_error && !message && <p className="hint ai-status error" role="status">{T('aiCheckFailed', stored.check_error)}{needsProxyNote(stored.check_error, isLocalAddress(stored.provider, stored.base_url)) ? ' ' + T('proxyNote') : ''}</p>}
      <fieldset disabled={busy || live || !stored}>
        <label>{T('aiProvider')}
          <select value={draft.provider} onChange={(event) => {
            const provider = event.target.value
            const saved = stored?.provider === provider ? stored : null
            set({ provider, model: saved?.model || PROVIDERS[provider][1], base_url: saved?.base_url || '', api_key: '' })
          }}>
            {Object.entries(PROVIDERS).map(([id, [label]]) => <option key={id} value={id}>{label}</option>)}
          </select>
        </label>
        {draft.provider === 'compatible' && <label>Base URL
          <input type="url" value={draft.base_url} placeholder="http://127.0.0.1:11434/v1"
                 onChange={(event) => set({ base_url: event.target.value })} />
        </label>}
        <label>{T('aiModel')}
          <input value={draft.model} onChange={(event) => set({ model: event.target.value })} />
        </label>
        <label>API Key
          <input type="password" autoComplete="new-password" value={draft.api_key}
                 placeholder={sameEndpoint && stored?.has_key ? T('aiKeySaved') : ''}
                 onChange={(event) => set({ api_key: event.target.value })} />
        </label>
        {compatible && !live && <label className="ai-switch" title={T('aiLessThinkingHint')}>
          <input type="checkbox" ref={lessSwitch} checked={draft.chose ? !!draft.less_thinking : usual}
                 onChange={(event) => set({ less_thinking: event.target.checked, chose: true })} />
          <span>{T('aiLessThinking')}<span className="hint">{T('aiLessThinkingHint')}</span></span>
        </label>}
        <div className="ai-actions">
          <button className="primary" disabled={!draft.model.trim()} onClick={() => act('save')}>{T('save')}</button>
          <button disabled={!draft.model.trim()} onClick={() => act('test')}>{T('aiTest')}</button>
          {stored?.configured && <button onClick={() => act('clear')}>{T('aiClear')}</button>}
        </div>
      </fieldset>
      {live && stored?.provider === 'compatible' && <fieldset disabled={busy}>
        <label className="ai-switch" title={T('aiLessThinkingHint')}>
          <input type="checkbox" ref={lessSwitch} checked={!!stored.less_thinking}
                 onChange={(event) => switchNow(event.target.checked)} />
          <span>{T('aiLessThinking')}<span className="hint">{T('aiLessThinkingHint')}</span></span>
        </label>
      </fieldset>}
    </section>
  )
}
