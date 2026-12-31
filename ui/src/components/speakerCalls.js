// Which request names a speaker. Kept apart from the sheet so that it can be tested.

// Whoever on the other side no voice told apart (speakers.py): one number in every
// meeting, so it is only ever moved, in this meeting, to somebody who has their own.
export const NOBODY = 0

const moveHere = (post, { live, meetingId, spk }, action, to) => live
  ? post('/meeting/reassign_speaker', { from_spk: spk, to_spk: to })
  : post(`/meeting/${meetingId}/speaker_edit`, { action, speaker_id: spk, target_id: to })

// Somebody else is picked for a speaker who has a name, or two without are put together.
export const changeTo = (post, sheet, to) => moveHere(post, sheet, 'merge', to)

// Somebody already known is picked for a speaker with no name. In a running meeting,
// `bind` also has their voice learned and reaches every meeting. The name it now has,
// where the sheet is the one to say it.
export async function pickKnown(post, { live, meetingId, spk }, member) {
  if (live && spk !== NOBODY) {
    const r = await post(`/speaker/${member.id}/bind`, { from_spk: spk })
    return r && r.ok ? r.name || member.name : null
  }
  await moveHere(post, { live, meetingId, spk }, 'bind', member.id)
  return null
}

// A name is typed. A voice told apart is named, and remembered. Somebody already named,
// nobody in particular, and after a meeting a number with no voice left to remember
// (a backup can have brought one in for several meetings) are changed to that person
// in this meeting only.
export async function typeName(post, { live, meetingId, spk, named, voiced }, name) {
  if (named || spk === NOBODY || (!live && !voiced)) {
    const m = await post('/speakers', { name })
    if (!m || m.id == null || m.id === spk) return { done: false }
    await changeTo(post, { live, meetingId, spk }, m.id)
    return { done: true }
  }
  await post(`/speaker/${spk}/rename`, { name })
  return { done: true, renamed: name }
}
