// The name the system shows for this app, which the Mac app takes from its own
// Info.plist. Texts write {app}; where nothing says otherwise it is the product's name.
// The build puts app/appname.txt in __APP_NAME__; the text here is for the tests alone.
const BUILT = typeof __APP_NAME__ === 'string' ? __APP_NAME__ : 'Deban Meeting'
export const appName = () => globalThis.window?.__DEBAN_APP_NAME__ || BUILT
export const named = (text) => (typeof text === 'string' ? text.split('{app}').join(appName()) : text)
