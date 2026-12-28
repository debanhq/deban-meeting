// What Deban's window does when a connected app asks for something. Dialogs and
// requests are passed in, so this runs under `node --test` as well.
//
// `ask(kind, data)` resolves to { ok } for an answered dialog and to null when it
// is dismissed. Only an explicit ok is a yes.
import { aiNotice, keepLanguage, voiceprintChoice } from './consentFlow.js'

// A meeting the plugin asked for. Unlike a start in the window, the recording
// question is always shown: the reminder setting does not apply to it.
// `said`: the language the app sent with its request, which is then not asked for.
export async function answerStart(io, id, said) {
  const no = () => io.post(`/connector/start/${id}/cancel`, {})
  const state = await io.api('/consent')
  if (!state) return no()
  if (state.ai && await aiNotice(io, state.ai) === null) return no()
  if (state.voiceprint === 'undecided' && await voiceprintChoice(io, state) === null) return no()
  const language = said ? null : state.language
  const answer = await io.ask('connector-start', language ? { language } : undefined)
  if (answer?.disconnect) return io.post('/connector/disconnect', {})
  if (answer?.ok !== true) return no()
  if (language && !await keepLanguage(io, answer.language)) return no()
  if (io.prepare) await io.prepare(id)  // the system's own questions, before anything records
  return io.post(`/connector/start/${id}/confirm`, {})
}

// What a card about a meeting left behind is headed and says. Where the recording is
// off for lack of room, it does not say "still recording": the words for that.
export function leftBehind(kind, data) {
  const off = data?.off ? 'Off' : ''
  if (kind === 'unattended_ended') return { title: 'conEndedTitle', body: `conEndedBody${off}` }
  if (kind === 'connector-still') return { title: `conStillTitle${off}`, body: `conStillBody${off}` }
  if (data?.paused) return { title: 'conAwayPausedTitle', body: 'conAwayPausedBody' }
  return { title: `conAwayTitle${off}`, body: `conAwayBody${off}` }
}

// Nobody may be at the computer: only a button answers. Dismissed is no answer.
export async function answerStill(io, still) {
  const answer = await io.ask('connector-still', still)
  if (answer?.ok === true) return io.post('/connector/end', {})
  if (answer?.ok === false) return io.post('/connector/still-there', {})
}

export async function answerAway(io, away) {
  const answer = await io.ask('connector-away', away)
  if (answer?.ok === true) return io.post('/connector/end', {})
  if (answer?.ok === false) return io.post('/connector/away-seen', {})  // the window stays, with its End button
}

export async function answerPair(io, pair) {
  const answer = await io.ask('connector-pair', pair)
  return io.post(`/connector/pair/${pair.id}/${answer?.ok === true ? 'approve' : 'deny'}`, {})
}
