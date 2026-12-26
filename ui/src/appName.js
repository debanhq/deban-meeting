// The name the system shows for this app, which the Mac app takes from its own
// Info.plist. Texts write {app}; where nothing says otherwise it is the product's name.
export const appName = () => globalThis.window?.__DEBAN_APP_NAME__ || 'Deban Meeting'
export const named = (text) => (typeof text === 'string' ? text.split('{app}').join(appName()) : text)
