// The switch in Settings that lets agents look up meetings, and the commands that
// connect one. Off until turned on here; absent where it is not offered yet.
import { useEffect, useRef, useState } from 'react'
import { api, post } from '../api.js'
import { getUiLang } from '../i18n.js'
import { copyFetched } from '../copyText.js'
import { AGENTS, agentText } from '../agentStrings.js'
import { IcCopy } from './Icons.jsx'

const Line = ({ d, size = 18 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{d}</svg>
)
// A plain terminal prompt: stands for "an agent", nobody's mark.
const PROMPT = <><rect x="3" y="4.5" width="18" height="15" rx="3" /><path d="m7.5 9.5 3 2.5-3 2.5M13 15h4" /></>
const CHECK = <path d="m5 12.5 4.5 4.5L19 7.5" />

export default function AgentAccess() {
  const [state, setState] = useState(null)
  const [asked, setAsked] = useState(null)  // what was just pressed, shown before the answer
  const [copied, setCopied] = useState('')
  const timer = useRef(0)
  useEffect(() => {
    api('/agent-access', { quiet: true }).then(setState)
    return () => clearTimeout(timer.current)
  }, [])

  if (!state?.available) return null
  const words = agentText(getUiLang())
  const on = asked ?? state.on
  const turn = async (event) => {
    const next = event.target.checked
    setAsked(next); setCopied('')
    // Where it could not be saved, what holds is asked for and shown.
    const answer = await post('/agent-access', { on: next }) || await api('/agent-access', { quiet: true })
    if (answer) setState(answer)
    setAsked(null)
  }
  const copy = async (key) => {
    if (!await copyFetched(Promise.resolve(state.commands[key]))) return
    clearTimeout(timer.current)
    setCopied(key)
    timer.current = setTimeout(() => setCopied(''), 2000)
  }
  return (
    <div className="card set-card agent-card" data-setting="agent-search">
      <div className="agent-row">
        <Line d={PROMPT} />
        <span id="agent-access-name">{words.name}</span>
        <label className="switch">
          <input type="checkbox" checked={on} disabled={asked !== null} onChange={turn}
            aria-labelledby="agent-access-name" aria-describedby="agent-access-note" />
          <span className="tr" />
        </label>
      </div>
      {/* Said before the switch is turned on, as well as while it is. */}
      <div className="hint agent-note" id="agent-access-note">{words.on}</div>
      {on && state.problem === 'move' && <div className="hint warn agent-note" role="alert">{words.move}</div>}
      {on && state.commands?.claude && (
        <div className="agent-copies">
          {state.shell && <span className="agent-shell">{state.shell}</span>}
          {AGENTS.map(([key, name]) => {
            const label = words.copy.replace('{name}', name)
            return (
              <button key={key} type="button" className={'agent-copy' + (copied === key ? ' done' : '')}
                data-copy={key} aria-label={label} title={label} onClick={() => copy(key)}>
                {copied === key ? <Line d={CHECK} size={15} /> : <IcCopy size={15} />}{name}
              </button>
            )
          })}
        </div>
      )}
      <span className="agent-said" aria-live="polite">{copied ? words.copied : ''}</span>
    </div>
  )
}
