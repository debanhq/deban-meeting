// The Mac shell's own bridge. Browsers and the Windows shell do not have it.
export const macBridge = () => globalThis.window?.webkit?.messageHandlers?.debanPermissions

export async function openScreenRecordingSettings(bridge = macBridge()) {
  // Asking first puts Deban in that list even if permission was never requested.
  await bridge.postMessage('screen').catch(() => {})
  await bridge.postMessage('screenSettings')
}

// Before a meeting begins: whatever macOS has not had answered is asked and
// answered first (a minute at most). `waiting` is told while that is so.
export async function answerSoundQuestions(mic, waiting, bridge = macBridge()) {
  if (!bridge) return
  const shown = setTimeout(() => waiting(true), 500)  // nothing to ask is answered at once
  try {
    await bridge.postMessage(mic ? 'prepareSoundAndMic' : 'prepareSound')
  } catch { /* the meeting starts and says itself what it cannot record */ } finally {
    clearTimeout(shown)
    waiting(false)
  }
}
