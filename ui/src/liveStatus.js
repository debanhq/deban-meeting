// Which notice applies. No imports, so it can be tested without the page.

// The sentence about the meeting's sound is chosen by the service, one at a time. These
// have no notice of their own; what the capture reports (computer_*, mic_missing) does,
// with its buttons.
export const SOUND_HINTS = ['lid_closed', 'mic_silent', 'computer_not_heard', 'not_recognised', 'no_voice']

export function soundHint(notice, platform) {
  if (!SOUND_HINTS.includes(notice)) return null
  // Windows has one more thing to look at when nothing comes from the computer.
  return { text: 'hint_' + notice, check: notice === 'computer_not_heard' && platform === 'windows' ? 'captionCheckWindows' : null }
}

// The status over a meeting whose recording is off for lack of room: the meeting goes on, and it
// is not to look as if it were being recorded.
export function recordingOffKey(mode, roomStop) {
  if (mode !== 'recording' || !roomStop) return null
  return roomStop.at ? 'pillRecStopped' : 'pillNotRecording'
}

// `said`: the capture's own notice about the microphone is up, or the lid is shut over it.
export function micMessage(problem, platform, said = false) {
  if (!problem || said) return null
  if (platform === 'mac') return 'micMac'
  if (platform === 'windows') return problem === 'denied' ? 'micDeniedWindows' : 'micUnavailableWindows'
  return 'micBrowser'
}

export function modelFailedKey(reason) {
  return reason === 'download' || reason === 'load' ? `modelFailed_${reason}` : 'modelFailed'
}

export function summaryReasonKey(code) {
  if (code === 'timeout') return 'summaryReason_timeout'
  if (['http_400', 'http_413', 'http_422'].includes(code)) return 'summaryReason_rejected'
  if (code === 'http_429') return 'summaryReason_limit'
  if (['http_401', 'http_403', 'http_404'].includes(code)) return 'summaryReason_key'
  if (code === 'connection_error') return 'summaryReason_connection'
  if (['no_usable_answer', 'empty_response', 'invalid_response', 'stream_error'].includes(code)) return 'summaryReason_unreadable'
  if (code === 'notice_required') return 'summaryReason_notice'
  if (code === 'missing_connection') return 'summaryReason_missing'
  if (code === 'lines_unsaved') return 'summaryReason_unsaved'
  return 'summaryReason_other'
}

// A reply that is still missing this long after its alert is not coming. Covers
// alerts saved before a failure was recorded, and a quit while generating.
export const STANCE_GIVE_UP_SEC = 120
export function stanceGivenUp(createdAt, now = Date.now() / 1000) {
  return typeof createdAt === 'number' && now - createdAt > STANCE_GIVE_UP_SEC
}

// Asks the window to show Settings at the AI connection, where the switch is.
export const openAiSettings = () => window.dispatchEvent(new Event('deban:ai-settings'))

// A card still waiting after this long is not going to be answered: the word that
// it failed can be lost when the window reconnects.
// A time of day, as the sentences about one give it.
export const clock = (seconds) => {
  const d = new Date(seconds * 1000)
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

export const ALERT_GIVE_UP_SEC = 180

// Deban's AI connection uses no proxy, which matters only for a server elsewhere.
export function needsProxyNote(code, local) {
  return code === 'connection_error' && !local
}

export function isLocalAddress(provider, baseUrl) {
  if (provider !== 'compatible') return false
  try {
    const host = new URL(baseUrl).hostname.replace(/^\[|\]$/g, '')
    return host === 'localhost' || host === '::1' || /^127\./.test(host)
  } catch {
    return false
  }
}

// Who the chip says spoke. A line the service could not tell was the user's or not is nobody's.
export function chipLabelKey(spk, unsure) {
  return unsure ? 'unsureSpeaker' : spk < 0 ? 'me' : null
}

// Another speaker has this one's lines now. A line marked unsure stays with the unknown
// speaker, as in the service: moved on screen, splitting it would give half to them.
export function merged(line, ev) {
  return line.spk === ev.from && !line.unsure ? { ...line, spk: ev.to, name: ev.name, named: ev.named !== false } : line
}

// A person said who spoke the line: it is not unsure any more.
export function reassigned(line, ev) {
  return { ...line, spk: ev.spk, name: ev.name, named: ev.named, unsure: false }
}
