import { useEffect, useRef } from 'react'
import SpeakerChip from './SpeakerChip.jsx'
import { T } from '../i18n.js'
import { withPauses } from '../pauseLines.js'

const atMinute = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })

export default function Transcript({ utterances, pauses, onSeek, onEdit, onReassign, onSplit, onDelete, activeUid, empty }) {
  const ref = useRef(null)
  useEffect(() => {
    const el = ref.current
    if (!el) return
    el.scrollTop = el.scrollHeight
    const id = requestAnimationFrame(() => { if (ref.current) ref.current.scrollTop = ref.current.scrollHeight })
    return () => cancelAnimationFrame(id)
  }, [])
  // When the captions lose height to something below them, the newest line stays in sight.
  const following = useRef(true)
  useEffect(() => {
    const el = ref.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const looked = () => { following.current = el.scrollHeight - el.scrollTop - el.clientHeight < 160 }
    const sized = new ResizeObserver(() => { if (following.current) el.scrollTop = el.scrollHeight })
    el.addEventListener('scroll', looked, { passive: true })
    sized.observe(el)
    return () => { sized.disconnect(); el.removeEventListener('scroll', looked) }
  }, [])
  useEffect(() => {
    const el = ref.current
    if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 160) {
      el.scrollTop = el.scrollHeight
    }
  }, [utterances, pauses])

  if (!utterances.length && !pauses?.length) return <div className="scroll" ref={ref}>{empty !== null && <div className="empty">{empty || T('waiting')}</div>}</div>
  return (
    <div className="scroll" ref={ref}>
      {withPauses(utterances, pauses).map(({ line: u, pause }) => {
        if (pause) return (
          <div className="pause-line" data-pause="" key={`pause-${pause.from}`}>
            {pause.to ? T('pauseSpan', atMinute(pause.from), atMinute(pause.to)) : T('pauseFrom', atMinute(pause.from))}
          </div>
        )
        const saved = !(u.uid < 0)  // one still waiting to be written cannot be changed yet
        return (
        <div className={'cap' + (activeUid === u.uid ? ' active' : '')} id={`utt-${u.uid}`} key={u.uid}>
          <div className="meta">
            <span className="ts" style={onSeek ? { cursor: 'pointer' } : {}}
                  onClick={() => onSeek && onSeek(u.off)}>{u.ts}</span>
            <SpeakerChip spk={u.spk} name={u.name} named={u.named} unsure={u.unsure} />
            {u.lang ? <span className="lang-tag">{u.lang}</span> : null}
            {u.marker ? <span>{u.marker}</span> : null}
            {saved && onReassign ? <span className="edit-btn" onClick={() => onReassign(u)}>⇄ {T('reassign')}</span> : null}
            {saved && onSplit ? <span className="edit-btn" onClick={() => onSplit(u)}>✂ {T('split')}</span> : null}
            {saved && onEdit ? <span className="edit-btn" onClick={() => onEdit(u)}>✎ {T('edit')}</span> : null}
            {saved && onDelete ? <span className="edit-btn danger" onClick={() => onDelete(u)}>✕ {T('del')}</span> : null}
          </div>
          <div className={'jp' + (u.revised ? ' revised' : '')}>{u.text}</div>
          {u.zh === '' && u.pendingZh
            ? <div className="zh pending">{T('translating')}</div>
            : (u.zh ? <div className="zh">{u.zh}</div> : null)}
        </div>
        )
      })}
    </div>
  )
}
