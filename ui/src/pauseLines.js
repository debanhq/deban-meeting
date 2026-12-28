// How long the running meeting has run, pauses left out. While it is paused that is where
// the open pause began, so a page that has just been opened says it too. null: not known.
export function meetingSeconds(mode, startedAt, pauses, now) {
  if (mode === 'recording') return startedAt ? now - startedAt : null
  if (mode !== 'paused') return null
  const open = (pauses || []).find((pause) => pause.to == null)
  return open ? open.at : null
}

// Where a meeting's record shows its pauses. "at" is a pause's place on the time line of
// the captions, which leaves the pauses out: a line that began no later stands before it.
export function withPauses(utterances, pauses) {
  const rows = []
  let next = 0
  const sorted = [...(pauses || [])].sort((a, b) => a.at - b.at || a.from - b.from)
  for (const line of utterances) {
    while (next < sorted.length && line.off != null && line.off > sorted[next].at) rows.push({ pause: sorted[next++] })
    rows.push({ line })
  }
  while (next < sorted.length) rows.push({ pause: sorted[next++] })
  return rows
}
