// The order of everything that has to be shown before a meeting may capture audio.
// Dialogs and requests are passed in, so this runs under `node --test` as well.
//
// `ask(kind, data)` resolves to { ok, checked } for an answered dialog and to
// null when it is dismissed. Dismissing never counts as an answer.

// true: acknowledged, false: declined for now, null: dismissed or not saved.
export async function aiNotice({ post, ask }, service) {
  const answer = await ask('ai', service)
  if (!answer) return null
  if (answer.ok && !await post('/consent/ai', { provider: service.provider, base_url: service.base_url })) return null
  return answer.ok
}

// true: enabled, false: not enabled, null: dismissed or not saved.
export async function voiceprintChoice({ post, ask }, state) {
  const answer = await ask('voiceprint', { download: !!state?.voice_model_missing })
  if (!answer) return null
  return await post('/consent', { voiceprint: answer.ok }) ? answer.ok : null
}

// The meeting's language, asked where the system's is none of Deban's: each in its own
// name, with the language of the speech and of what is written for the person.
export const MEETING_LANGUAGES = [
  { name: 'English', lang: 'en', src_lang: 'en', out_lang: 'en' },
  { name: '日本語', lang: 'ja', src_lang: 'ja', out_lang: 'ja' },
  { name: '简体中文', lang: 'zh-Hans', src_lang: 'zh', out_lang: 'zh' },
  { name: '繁體中文', lang: 'zh-Hant', src_lang: 'zh', out_lang: 'zh-Hant' },
]

// true: chosen and saved, false: dismissed or not saved. Dismissed is never a choice.
export async function languageChoice({ post, ask }) {
  const chosen = await ask('language')
  if (!chosen?.src_lang) return false
  return !!await post('/settings', { src_lang: chosen.src_lang, out_lang: chosen.out_lang })
}

// Resolves true only when the meeting may start.
export async function confirmBeforeStart(io) {
  const state = await io.api('/consent')
  if (!state) return false
  if (state.language && !await languageChoice(io)) return false
  if (state.ai && await aiNotice(io, state.ai) === null) return false
  if (state.voiceprint === 'undecided' && await voiceprintChoice(io, state) === null) return false
  if (state.recording_notice) {
    // Last on purpose: its button is the click that browser capture needs.
    const answer = await io.ask('recording')
    if (!answer?.ok) return false
    if (answer.checked) await io.post('/consent', { recording_notice: false })
  }
  return true
}
