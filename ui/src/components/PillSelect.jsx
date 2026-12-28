import { useState } from 'react'
import { IcChev } from './Icons.jsx'

// `quiet`: the usual value, which the button does not spell out.
export default function PillSelect({ prefix, value, options, onChange, title, quiet }) {
  const [open, setOpen] = useState(false)
  const cur = options.find((o) => String(o.value) === String(value))
  return (
    <div className="pillselect">
      <button type="button" className="ps-btn" title={title} aria-label={title ? `${title}: ${cur ? cur.label : ''}` : undefined}
              aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        {prefix}{cur && value !== quiet ? cur.label : ''} <IcChev size={10} />
      </button>
      {open && (
        <>
          <div className="menu-backdrop" onClick={() => setOpen(false)} />
          <div className="dl-menu ps-menu" onClick={() => setOpen(false)}>
            {options.map((o) => (
              <a key={String(o.value)} className={String(o.value) === String(value) ? 'on' : ''}
                 onClick={() => onChange(o.value)}>{o.label}</a>
            ))}
          </div>
        </>
      )}
    </div>
  )
}
