// Which notice applies. No imports, so it can be tested without the page.

export const CAPTION_WAIT_SEC = 30

// The hint shown in place of "waiting" once a meeting has had no caption for a while.
// `elapsed` is the recorded time, so it stands still during a pause.
// B: nothing from the computer. C: sound, but nothing recognised. A: it cannot be told.
// Where the capture has said why the computer's sound is missing, that notice stands
// alone: A and B would only say the same, with less known.
export function captionHint({ elapsed, captions, sysHeard, computerSaid = false }) {
  if (captions > 0 || !(elapsed >= CAPTION_WAIT_SEC)) return null
  if (computerSaid && sysHeard !== true) return null
  if (typeof sysHeard !== 'boolean') return 'A'
  return sysHeard ? 'C' : 'B'
}

// The line under it that says what to check; C has none.
export function captionCheck(hint, platform) {
  if (hint !== 'A' && hint !== 'B') return null
  return platform === 'mac' ? 'captionCheckMac' : platform === 'windows' ? 'captionCheckWindows' : null
}

// The status over a meeting whose recording is off for lack of room: the meeting goes on, and it
// is not to look as if it were being recorded.
export function recordingOffKey(mode, roomStop) {
  if (mode !== 'recording' || !roomStop) return null
  return roomStop.at ? 'pillRecStopped' : 'pillNotRecording'
}

// `said`: the capture's own notice about the microphone is up, which is enough.
export function micMessage(problem, platform, said = false) {
  if (!problem || said) return null
  if (platform === 'mac') return 'micMac'
  if (platform === 'windows') return problem === 'denied' ? 'micDeniedWindows' : 'micUnavailableWindows'
  return 'micBrowser'
}

// Why the speech model is not ready, as the service tells it; where it cannot tell, nothing is guessed.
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
