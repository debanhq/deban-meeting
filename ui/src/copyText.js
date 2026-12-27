// Copies text that has yet to be fetched. WebKit, which the Mac app is, lets the
// clipboard be written only from the press itself, so it is handed the promise of
// the text. False when the clipboard would not take it.
export async function copyFetched(fetching, clipboard = globalThis.navigator?.clipboard, Item = globalThis.ClipboardItem) {
  fetching.catch(() => {})  // also seen by the caller; never left unhandled here
  try {
    if (Item && clipboard?.write) {
      await clipboard.write([new Item({ 'text/plain': fetching.then((text) => new Blob([text], { type: 'text/plain' })) })])
      return true
    }
  } catch { /* an engine that does not take a promise: the plain way */ }
  try {
    await clipboard.writeText(await fetching)
    return true
  } catch {
    return false
  }
}
