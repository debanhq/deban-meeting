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
