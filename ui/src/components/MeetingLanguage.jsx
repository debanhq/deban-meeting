import { useEffect, useState } from 'react'
import { T } from '../i18n.js'
import { api, post } from '../api.js'
import { MEETING_LANGUAGES } from '../consentFlow.js'

// In the running meeting's bar: what is being listened for, and the way to put it right.
export default function MeetingLanguage() {
  const [language, setLanguage] = useState('')
  useEffect(() => {
    const read = () => api('/settings', { quiet: true }).then((c) => { if (c) setLanguage(c.src_lang) })
    const changed = ({ detail }) => { if ('src_lang' in detail) setLanguage(detail.src_lang) }
    read()
    window.addEventListener('deban-settings', changed)
    return () => window.removeEventListener('deban-settings', changed)
  }, [])
  const choose = async (value) => {
    const before = language
    setLanguage(value)
    if (!await post('/settings', { src_lang: value })) setLanguage(before)
  }
  if (!language) return null
  return (
    <select className="meeting-lang" title={T('langSrc')} aria-label={T('langSrc')} value={language} onChange={(e) => choose(e.target.value)}>
      {MEETING_LANGUAGES.map((l) => <option key={l.value} value={l.value}>{T(l.key)}</option>)}
    </select>
  )
}
