// Beside a meeting app the window is narrow: the side bar and the topics column are put
// away there, and can be opened again, so that the captions keep the room.
import { useEffect, useState } from 'react'

const NARROW = '(max-width: 799px)'

export function useNarrow() {
  const [narrow, setNarrow] = useState(() => !!globalThis.window?.matchMedia?.(NARROW).matches)
  useEffect(() => {
    const query = window.matchMedia(NARROW)
    const changed = () => setNarrow(query.matches)
    changed()
    query.addEventListener('change', changed)
    return () => query.removeEventListener('change', changed)
  }, [])
  return narrow
}
