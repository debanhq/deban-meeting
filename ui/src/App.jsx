import { useEffect, useLayoutEffect, useRef, useState, useCallback } from 'react'
import { appName } from './appName.js'
import { isImeKey } from './keyboard.js'
import { T, getUiLang, onLangChange, setPanelLang } from './i18n.js'
import { connectorText } from './connectorStrings.js'
import { api, post } from './api.js'
import { authFetch, events, onRefused } from './auth.js'
import { prepareCapture } from './capture.js'
import { confirmBeforeStart, aiNotice } from './consent.js'
import { answerSoundQuestions, macBridge, openScreenRecordingSettings } from './macShell.js'
import { useNarrow } from './narrow.js'
import { copyFetched } from './copyText.js'
import Live from './views/Live.jsx'
import Meetings from './views/Meetings.jsx'
import Library from './views/Library.jsx'
import People from './views/People.jsx'
import Settings from './views/Settings.jsx'
import DesktopOnboarding from './components/DesktopOnboarding.jsx'
import InterventionCard from './components/InterventionCard.jsx'
import { ALERT_GIVE_UP_SEC, clock, modelFailedKey, recordingOffKey, soundHint, reassigned } from './liveStatus.js'
import { ModalHost, modal } from './components/Modal.jsx'
import TooltipHost from './components/TooltipHost.jsx'
import { IcCalendar, IcDoc, IcUsers, IcPanelL, IcX, IcSettings } from './components/Icons.jsx'

function beep(times) {
  try {
    const ac = new (window.AudioContext || window.webkitAudioContext)()
    for (let i = 0; i < times; i++) {
      const o = ac.createOscillator(), g = ac.createGain()
      o.connect(g); g.connect(ac.destination)
      o.frequency.value = 880; g.gain.value = 0.12
      o.start(ac.currentTime + i * 0.25); o.stop(ac.currentTime + i * 0.25 + 0.15)
    }
  } catch {}
}

// "meetings" is the calendar page; "live" is the running meeting, and that same page
// when none runs.
const NAV = [
  ['meetings', IcCalendar, 'navMeetings'], ['people', IcUsers, 'people'], ['library', IcDoc, 'library'],
]

function IvDock({ children, resetKey }) {
  const [pos, setPos] = useState(null)
  const drag = useRef(null)
  useEffect(() => { setPos(null) }, [resetKey])
  // Under the meeting's bar wherever that is, so that it never lies over End: notices
  // above push the bar down. Looked at again whenever the window draws or changes size.
  const [below, setBelow] = useState(null)
  const [, setSize] = useState(0)
  useEffect(() => {
    const resized = () => setSize((n) => n + 1)
    window.addEventListener('resize', resized)
    return () => window.removeEventListener('resize', resized)
  }, [])
  useLayoutEffect(() => {
    const bar = document.querySelector('.live-bar')
    const y = bar ? Math.round(bar.getBoundingClientRect().bottom) + 8 : null
    if (y !== below) setBelow(y)
  })
  const onDown = (e) => {
    if (!e.target.closest('.iv-card .head') || e.target.closest('.x, .lang-toggle')) return
    const box = e.currentTarget.getBoundingClientRect()
    drag.current = { dx: e.clientX - box.left, dy: e.clientY - box.top, w: box.width }
    const move = (ev) => setPos({
      x: Math.max(0, Math.min(window.innerWidth - drag.current.w, ev.clientX - drag.current.dx)),
      y: Math.max(0, Math.min(window.innerHeight - 48, ev.clientY - drag.current.dy)),
    })
    const up = () => { window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', up) }
    window.addEventListener('mousemove', move); window.addEventListener('mouseup', up)
    e.preventDefault()
  }
  return (
    <div className={'iv-dock' + (pos ? ' moved' : '')} style={pos ? { left: pos.x, top: pos.y, right: 'auto', maxHeight: `calc(100vh - ${pos.y + 16}px)` }
      : below !== null ? { top: below, maxHeight: `calc(100vh - ${below + 16}px)` } : undefined} onMouseDown={onDown}>
      {children}
    </div>
  )
}

// Said only once the copy has taken a while, so that nobody takes the app for stuck.
function useSlow(since) {
  const [slow, setSlow] = useState(false)
  useEffect(() => {
    if (since == null) { setSlow(false); return }
    const t = setTimeout(() => setSlow(true), Math.max(0, since * 1000 + 5000 - Date.now()))
    return () => clearTimeout(t)
  }, [since])
  return slow
}

// The copy of an earlier version's data is being made. There is nothing to do but wait.
function CopyingScreen({ since }) {
  const slow = useSlow(since)
  return (
    <div className="startup-error"><div className="fatal-card" data-screen="copying">
      <div className="fatal-title">{appName()}</div>
      {slow && <p className="fatal-msg" role="status">{T('upgradeRunning')}</p>}
    </div></div>
  )
}

// The copy of an earlier version's data could not be made. Nothing has been
// changed, so there is a way on from here: retry, or go and look at the files.
function BackupFailedScreen({ error }) {
  const [now, setNow] = useState(error)
  const [busy, setBusy] = useState(null)  // when the retry began
  const [tried, setTried] = useState(false)
  const slow = useSlow(busy)
  const retry = async () => {
    setBusy(Date.now() / 1000)
    const status = await post('/boot/retry', {})
    if (status && !status.boot_error) { window.location.reload(); return }
    if (status) setNow(status.boot_error)
    setTried(true)
    setBusy(null)
  }
  const size = now.need >= 1e9 ? `${(now.need / 1e9).toFixed(1)} GB` : `${Math.ceil((now.need || 0) / 1e6)} MB`
  return (
    <div className="startup-error"><div className="fatal-card" data-fatal="backup_failed">
      <div className="fatal-title">{T('upgradeFailedTitle')}</div>
      <p className="fatal-msg">{T('upgradeFailed')}</p>
      <p className="fatal-msg" role="alert">{now.reason === 'space' ? T('upgradeFailedSpace', size) : T('upgradeFailedCopy')}</p>
      <div className="fatal-actions">
        <button className="primary" data-action="retry-copy" disabled={busy != null} onClick={retry}>{T('fatalRetry')}</button>
        <button className="ghost" data-action="open-data-folder" onClick={() => post('/boot/open-data-folder', {})}>{T('openDataFolder')}</button>
      </div>
      {tried && busy == null && <div className="hint warn">{T('upgradeStillFailed')}</div>}
      {slow && <div className="hint" role="status">{T('upgradeRunning')}</div>}
      <div className="hint">{T('fatalLogHint')}</div>
    </div></div>
  )
}

export default function App() {
  const [desktopOnboarding, setDesktopOnboarding] = useState(window.__DEBAN_DESKTOP__ === true ? null : false)
  useEffect(() => {
    if (window.__DEBAN_DESKTOP__ === true) api('/desktop/onboarding').then(value => {
      setDesktopOnboarding(!value?.completed)
      // Finished before, the microphone perhaps left for later: a window that came for first use may go.
      if (value?.completed) macBridge()?.postMessage('onboardingDone').catch(() => {})
    })
  }, [])
  const [aiPending, setAiPending] = useState(false)
  const [tidying, setTidying] = useState(false)
  const [locked, setLocked] = useState(false)   // opened without this run's access link
  useEffect(() => onRefused(() => setLocked(true)), [])
  const [undeleted, setUndeleted] = useState(0)
  const [copyStopped, setCopyStopped] = useState(false)  // no backup copy of this meeting's sound
  const [unrecovered, setUnrecovered] = useState(0)      // meetings whose sound could not be recovered
  const [diskLow, setDiskLow] = useState(false)          // less room is left than a recording is made with
  const [stopLine, setStopLine] = useState(0)            // that much, in MB
  const [roomStop, setRoomStop] = useState(null)         // the running meeting is not recorded for it: {at, saved}
  const [textByHand, setTextByHand] = useState('')       // the clipboard would not take it: shown, selected
  const [sound, setSound] = useState({ computer: '', microphone: '' })  // what the running meeting is not getting
  const [soundNotice, setSoundNotice] = useState(null)  // the one sentence about the sound, chosen by the service
  const [askingSound, setAskingSound] = useState(false)  // macOS is asking, and the meeting waits
  const [screenGranted, setScreenGranted] = useState(false)  // someone who gave screen recording before
  const showAiNotice = () => api('/consent', { quiet: true }).then((state) => { if (state?.ai) return aiNotice(state.ai) })
  // A connection saved before this notice existed: show it once the app is open.
  useEffect(() => { if (desktopOnboarding === false) showAiNotice() }, [desktopOnboarding])
  const [view, setView] = useState('live')
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [bootError, setBootError] = useState(null)
  const [copying, setCopying] = useState(null)  // since when earlier data is being copied
  const wasCopying = useRef(false)
  const [asrError, setAsrError] = useState('')
  const [asrReason, setAsrReason] = useState('')  // 'download', 'load', or not known
  const [starting, setStarting] = useState(false)
  const capture = useRef(null)
  const startingRef = useRef(false)
  const startMeetingRef = useRef(null)
  const toastTimer = useRef(null)
  const flash = (key, ...args) => {
    setToast(T(key, ...args))
    clearTimeout(toastTimer.current)
    toastTimer.current = setTimeout(() => setToast(''), 6000)
  }
  // Every caption of the meeting, also those the disk would not take.
  const copyAllText = async () => {
    const asked = api('/unsaved-text', { quiet: true })
    const copied = await copyFetched(asked.then((r) => { if (!r?.text) throw new Error('nothing'); return r.text }))
    const result = await asked
    if (!result) flash('copyTextFailed')
    else if (!result.text) flash('copyNothing')
    else if (copied) flash('copiedAllText', result.lines)
    else setTextByHand(result.text)
  }
  const [conn, setConn] = useState('connecting')
  const [mode, setMode] = useState('idle')
  const [pausedByApp, setPausedByApp] = useState(false)  // says why no captions come
  const [llmOn, setLlmOn] = useState(false)
  const [llmError, setLlmError] = useState('')
  const [alertMissed, setAlertMissed] = useState('')
  const [translationMissed, setTranslationMissed] = useState(false)
  const [settingsTab, setSettingsTab] = useState(null)  // where Settings opens when a notice sends there
  const [thinkLess, setThinkLess] = useState(false)  // a missed alert that the "think less" switch could help
  const [llmLocal, setLlmLocal] = useState(true)
  const [micProblem, setMicProblem] = useState(null)  // why the user's voice is not being recorded (desktop)
  const [micLost, setMicLost] = useState(false)  // the browser's microphone stopped during the meeting
  const [summarizing, setSummarizing] = useState([])
  const [ready, setReady] = useState(false)
  const [modelProg, setModelProg] = useState(null)
  const [modelsWaiting, setModelsWaiting] = useState(false)  // started for the plugin: not fetched until asked
  const [voiceAltered, setVoiceAltered] = useState(false)  // the speaker model's files are not right: not used
  useEffect(() => {
    if (ready) { setModelProg(null); return }
    const tick = () => api('/models/status').then((m) => { if (m) { setModelProg(m.total ? { done: m.done, total: m.total } : null); setReady(m.pipeline_ready); setAsrError(m.asr_error || ''); setAsrReason(m.asr_error_reason || ''); setModelsWaiting(!!m.waiting) } })
    tick(); const t = setInterval(tick, 2000); return () => clearInterval(t)
  }, [ready])
  const [micOn, setMicOn] = useState(true)
  const [autoEnd, setAutoEnd] = useState(true)
  const [rosterLocked, setRosterLocked] = useState(false)
  const [meetingId, setMeetingId] = useState(null)
  const [startedAt, setStartedAt] = useState(null)
  const [liveTitle, setLiveTitle] = useState('')
  const [toast, setToast] = useState('')
  const [warning, setWarning] = useState(null)  // why the last meeting ended on its own
  const [notSaved, setNotSaved] = useState('')  // a recording that was not saved: held by the service until closed
  const [savedUpTo, setSavedUpTo] = useState(null)  // how far one goes that was made from its copy
  const [archiving, setArchiving] = useState(false)  // an ended meeting is still being worked on
  const [unsaved, setUnsaved] = useState(0)  // captions the database has not taken yet
  const [recLost, setRecLost] = useState([])  // meetings whose recording was not saved
  const dismissRecLost = (id) => {
    setRecLost((list) => list.filter((m) => m.id !== id))
    post(`/meeting/${id}/recording-notice/seen`)  // remembered by the service, not the window
  }
  const [quitting, setQuitting] = useState(false)
  const [unfinished, setUnfinished] = useState(0)  // stretches of speech not written down yet
  const [rosterTick, setRosterTick] = useState(0)
  const [histTick, setHistTick] = useState(0)
  const [openId, setOpenId] = useState(null)
  const [openIv, setOpenIv] = useState(null)
  const [homeTick, setHomeTick] = useState(0)  // the meetings icon: back to the calendar page
  const lastMode = useRef('idle')
  const [utts, setUtts] = useState([])
  const [pauses, setPauses] = useState([])  // of the running meeting
  const [suggests, setSuggests] = useState({})
  const [topics, setTopics] = useState([])
  const [ivs, setIvs] = useState([])
  const [currentIv, setCurrentIv] = useState(null)
  const [, forceRender] = useState(0)
  const liveRef = useRef({ armed: false })
  const preRef = useRef(new Set())

  const rerender = useCallback(() => forceRender((x) => x + 1), [])
  useEffect(() => {
    const open = () => { setSettingsTab('ai'); setSettingsOpen(true) }
    window.addEventListener('deban:ai-settings', open)
    return () => window.removeEventListener('deban:ai-settings', open)
  }, [])
  useEffect(() => onLangChange(rerender), [rerender])
  useEffect(() => {
    let timer
    const h = () => {
      setToast(T('apiError'))
      clearTimeout(timer)
      timer = setTimeout(() => setToast(''), 4000)
    }
    window.addEventListener('api-error', h)
    return () => { window.removeEventListener('api-error', h); clearTimeout(timer) }
  }, [])

  // A card about a running meeting: its page, with the End button, goes behind it.
  // What is open stays open (Settings and what is half typed there), and nothing
  // is switched from under somebody typing.
  useEffect(() => {
    const behind = () => { if (!/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName)) setView('live') }
    window.addEventListener('deban-meeting-behind', behind)
    return () => window.removeEventListener('deban-meeting-behind', behind)
  }, [])

  // The Mac app: its Dock icon was clicked while a connected app's meeting records.
  useEffect(() => {
    const show = () => { setSettingsOpen(false); setView('live') }
    window.addEventListener('deban-show-meeting', show)
    return () => window.removeEventListener('deban-show-meeting', show)
  }, [])

  useEffect(() => {
    const onOpen = () => {
      setConn('ok')
      // What was asked while nobody was listening was said to nobody: looked at again.
      window.dispatchEvent(new Event('deban-connector'))
      setUtts([]); setIvs([])
      liveRef.current.armed = false
      setTimeout(() => { liveRef.current.armed = true }, 1500)
    }
    const onMessage = (e) => {
      const ev = JSON.parse(e.data)
      switch (ev.type) {
        case 'fatal':
          setBootError({ code: ev.code, detail: ev.detail, reason: ev.reason, need: ev.need, damaged: ev.damaged })
          break
        case 'models':
          setModelProg(ev.total ? { done: ev.done, total: ev.total } : null)
          break
        case 'state':
          // The first word of each connection (id -1) says whose language holds.
          if ('plugin_lang' in ev || ev.id === -1) setPanelLang(ev.plugin_lang || '', ev.ui_lang)
          if ('mode' in ev) setMode(ev.mode)
          if ('paused_by_app' in ev) setPausedByApp(!!ev.paused_by_app)
          if ('pauses' in ev) setPauses(ev.pauses || [])
          if ('meeting_id' in ev) setMeetingId(ev.meeting_id || null)
          if ('topics' in ev) setTopics(ev.topics)
          if ('started_at' in ev) setStartedAt(ev.started_at || null)
          if ('title' in ev) setLiveTitle(ev.title || '')
          if ('llm_on' in ev) setLlmOn(ev.llm_on !== false)
          if ('llm_error' in ev) setLlmError(ev.llm_error || '')
          if ('llm_local' in ev) setLlmLocal(!!ev.llm_local)
          if ('sound_notice' in ev) setSoundNotice(ev.sound_notice || null)
          if ('unsaved' in ev) setUnsaved(ev.unsaved || 0)
          if ('recording_lost' in ev) setRecLost(ev.recording_lost || [])
          if ('quitting' in ev) setQuitting(!!ev.quitting)
          if ('unfinished' in ev) setUnfinished(ev.unfinished || 0)
          if ('mic_problem' in ev) setMicProblem(ev.mic_problem || null)
          if ('summarizing' in ev) setSummarizing(ev.summarizing || [])
          if (ev.mode === 'idle') setMicLost(false)
          if ('ai_notice_pending' in ev) setAiPending(!!ev.ai_notice_pending)
          if ('tidying' in ev) setTidying(!!ev.tidying)
          if ('archiving' in ev) setArchiving(ev.archiving.length > 0)
          if ('upgrading_since' in ev) {
            // Everything the page asked for while the copy was made was refused: start over.
            if (ev.upgrading_since == null && wasCopying.current && !ev.boot_error) window.location.reload()
            wasCopying.current = ev.upgrading_since != null
            setCopying(ev.upgrading_since)
          }
          if ('undeleted' in ev) setUndeleted(ev.undeleted || 0)
          if ('copy_stopped' in ev) setCopyStopped(!!ev.copy_stopped)
          if ('not_saved' in ev) setNotSaved(ev.not_saved || '')
          if ('saved_up_to' in ev) setSavedUpTo(ev.saved_up_to || null)
          if ('sound' in ev) setSound(ev.sound || { computer: '', microphone: '' })
          if ('unrecovered' in ev) setUnrecovered(ev.unrecovered || 0)
          if ('disk_low' in ev) setDiskLow(!!ev.disk_low)
          if ('stop_line_mb' in ev) setStopLine(ev.stop_line_mb)
          if ('room_stop' in ev) setRoomStop(ev.room_stop || null)
          if ('ready' in ev) setReady(ev.ready !== false && !ev.asr_loading)
          if (ev.boot_error) setBootError(ev.boot_error)
          if ('asr_error' in ev) { setAsrError(ev.asr_error || ''); setAsrReason(ev.asr_error_reason || '') }
          if ('models_waiting' in ev) setModelsWaiting(!!ev.models_waiting)
          if ('voice_model_altered' in ev) setVoiceAltered(!!ev.voice_model_altered)
          if (ev.mode === 'idle' && capture.current) {
            capture.current.close()
            capture.current = null
            startMeetingRef.current = null
          }
          if ('mic' in ev) setMicOn(ev.mic !== false)
          if ('auto_end' in ev) setAutoEnd(ev.auto_end !== false)
          if ('roster_locked' in ev) setRosterLocked(!!ev.roster_locked)
          // A meeting that begins while earlier ones are looked at is brought up, once.
          if (ev.mode === 'recording' && lastMode.current === 'idle') setView((v) => (v === 'meetings' ? 'live' : v))
          if ('mode' in ev) lastMode.current = ev.mode
          break
        case 'settings':  // also changed from outside the window: by a connected app's page
          window.dispatchEvent(new CustomEvent('deban-settings', { detail: ev }))
          break
        case 'meeting_updated':  // translations of a saved summary arrived
          setHistTick((t) => t + 1)
          break
        case 'meeting_done':
          if (ev.failed) {  // it could not be written: never "saved"
            setWarning('not_saved')
            setToast('')
          } else if (ev.warning) {
            // A warning that stays, instead of saying it was saved.
            // A recording that was not saved has its own banner, from the service's state.
            if (!ev.warning.startsWith('not_recorded')) setWarning((known) => known === 'stalled' ? known : ev.warning)  // the page saw the cause itself
            setToast('')
          } else if (ev.unsaved) {
            // Not "saved": the banner stays until they are.
            setToast(T('unsavedDoneToast', ev.unsaved))
            setTimeout(() => setToast(''), 9000)
          } else {
            setToast(T(ev.summary_failed ? 'summaryFailedToast' : 'archivedDone'))
            setTimeout(() => setToast(''), ev.summary_failed ? 9000 : 4000)
          }
          setHistTick((t) => t + 1)
          break
        case 'notice':
          if (ev.text === 'auto_ended') { setToast(T('autoEnded')); setTimeout(() => setToast(''), 8000) }
          if (ev.text === 'audio_lost') flash(window.__DEBAN_DESKTOP__ === true ? 'desktopAudioLost' : 'captureLost')
          break
        case 'reset':
          setUtts([]); setIvs([]); setCurrentIv(null); setSuggests({}); setAlertMissed(''); setThinkLess(false); setTranslationMissed(false); setMicLost(false)
          break
        case 'alert_missed':
          setAlertMissed(ev.reason || 'error')
          setThinkLess(!!ev.think_less)
          break
        case 'translation_missed':
          setTranslationMissed(true)
          break
        case 'spk_suggest':
          setSuggests((m) => ({ ...m, [ev.spk]: { member: ev.member, name: ev.name } }))
          break
        case 'spk_suggest_clear':
          setSuggests((m) => { const n = { ...m }; delete n[ev.spk]; return n })
          break
        case 'utterance':
          setUtts((u) => [...u.slice(-400), { ...ev, uid: ev.uid, zh: '', pendingZh: ev.pending_tr !== false }])
          break
        case 'utterance_saved':  // shown while it waited to be written
          setUtts((u) => u.map((x) => x.uid === ev.temp ? { ...x, uid: ev.uid, pendingZh: ev.pending_tr } : x))
          break
        case 'translation':
          setUtts((u) => u.map((x) => x.uid === ev.uid ? { ...x, zh: ev.text, pendingZh: false } : x))
          break
        case 'revise':
          setUtts((u) => u.map((x) => {
            const f = ev.fixes.find((f) => f.uid === x.uid)
            return f ? { ...x, text: f.text, zh: f.translation || x.zh, revised: true } : x
          }))
          break
        case 'topics':
          setTopics(ev.topics)
          break
        case 'intervention_pre': {
          if (ev.replay || !liveRef.current.armed) break
          const pre = { ...ev, iv_id: 'pre-' + ev.uid, pending: true }
          preRef.current.add(ev.uid)
          setIvs((l) => [pre, ...l.filter((x) => x.uid !== ev.uid)])
          setCurrentIv(pre)
          beep(3)
          setTimeout(() => {
            if (!preRef.current.delete(ev.uid)) return
            setIvs((l) => l.filter((x) => !(x.pending && x.uid === ev.uid)))
            setCurrentIv((c) => (c && c.pending && c.uid === ev.uid) ? { ...c, cancelled: true, cancelReason: 'error' } : c)
          }, ALERT_GIVE_UP_SEC * 1000)
          break
        }
        case 'intervention': {
          const hadPre = preRef.current.delete(ev.uid)
          setIvs((l) => [ev, ...l.filter((x) => !(x.pending && x.uid === ev.uid))])
          setCurrentIv((c) => (c && c.pending && c.uid === ev.uid) ? ev : c)
          if (!hadPre && !ev.replay && ev.kind === 'RESPOND' && (ev.id === -1 || liveRef.current.armed)) {
            setCurrentIv(ev)
            beep(3)
          }
          break
        }
        case 'intervention_update':
        {
          const patch = { replies: ev.replies, ...(ev.ask_native ? { ask_native: ev.ask_native } : {}),
            ...(ev.explaining === false ? { explaining: false } : {}) }
          setIvs((l) => l.map((x) => x.iv_id === ev.iv_id ? { ...x, ...patch } : x))
          setCurrentIv((c) => (c && c.iv_id === ev.iv_id) ? { ...c, ...patch } : c)
        }
          break
        case 'intervention_cancel':
          preRef.current.delete(ev.uid)
          setIvs((l) => l.filter((x) => !(x.pending && x.uid === ev.uid)))
          setCurrentIv((c) => (c && c.pending && c.uid === ev.uid) ? { ...c, cancelled: true, cancelReason: ev.reason || 'none' } : c)
          break
        case 'roster':
          setRosterTick((t) => t + 1)
          break
        case 'connector':
          window.dispatchEvent(new Event('deban-connector'))
          break
        case 'speaker':
          setUtts((u) => u.map((x) => x.spk === ev.spk ? { ...x, name: ev.name, named: true } : x))
          setSuggests((m) => { const n = { ...m }; delete n[ev.spk]; return n })
          break
        case 'utterance_delete':
          setUtts((u) => u.filter((x) => x.uid !== ev.uid))
          break
        case 'utterance_speaker':
          setUtts((u) => u.map((x) => x.uid === ev.uid ? reassigned(x, ev) : x))
          break
        case 'utterance_split':
          setUtts((u) => {
            const i = u.findIndex((x) => x.uid === ev.orig.uid)
            if (i < 0) return u
            const next = [...u]
            next[i] = { ...next[i], text: ev.orig.text, zh: ev.orig.zh, revised: false, pendingZh: false }
            next.splice(i + 1, 0, { ...ev.new, pendingZh: false })
            return next
          })
          break
        case 'speaker_merge':
          setUtts((u) => u.map((x) => x.spk === ev.from ? { ...x, spk: ev.to, name: ev.name, named: ev.named !== false } : x))
          setSuggests((m) => { const n = { ...m }; delete n[ev.from]; return n })
          break
        default:
          break
      }
    }
    const stream = events('/events', { onOpen, onError: () => setConn('dead'), onMessage })
    return () => stream.close()
  }, [])

  const onRenamed = (spk, name) =>
    setUtts((u) => u.map((x) => x.spk === spk ? { ...x, name, named: true } : x))

  const ctl = {
    starting,
    start: async (opts) => {
      if (startingRef.current || capture.current) return
      if (!ready) {
        if (!modelsWaiting) flash(tidying ? 'tidying' : asrError ? 'modelFailedShort' : 'modelLoadingToast')  // waiting: the notice on screen says it
        return
      }
      startingRef.current = true
      setStarting(true)
      let candidate
      try {
        // Nothing is captured, not even a browser share prompt, before this.
        if (!await confirmBeforeStart()) return
        candidate = window.__DEBAN_DESKTOP__ === true
          ? { enableMic: async () => {}, disableMic: () => {}, close: () => {},
              start: () => ({ enableMic: async () => {}, disableMic: () => {}, close: () => {}, stop: async () => {} }) }
          : await prepareCapture()
        const mic = !!opts.mic
        // In the Mac app nothing begins, and no time is counted, until macOS has had its answers.
        if (window.__DEBAN_DESKTOP__ === true) await answerSoundQuestions(mic, setAskingSound)
        if (mic) {
          await candidate.enableMic(() => {
            if (capture.current) { setMicLost(true); void post('/meeting/mic', { on: false }) }
          })
        }
        const result = await post('/meeting/start', { ...opts, consent: true })
        if (!result?.meeting_id) {
          candidate.close()
          if (result?.error === 'not_ready') setReady(false)
          flash(result?.error === 'busy' ? 'busyMeeting' : result?.error === 'not_ready' ? 'modelLoadingToast'
            : result?.error === 'disk_full' ? 'diskFullStart' : 'apiError')
          return
        }
        const mid = result.meeting_id
        startMeetingRef.current = mid
        setWarning(null)
        capture.current = candidate.start(mid, (reason) => {
          capture.current = null
          startMeetingRef.current = null
          const stalled = reason === 'stalled'
          if (stalled) setWarning(reason)  // shown even if the server does not answer
          void post(`/meeting/${mid}/capture-ended${stalled ? '?stalled=true' : ''}`, {}, { quiet: true })
        })
        setView('live')
      } catch (error) {
        candidate?.close()
        flash(['captureUnsupported', 'captureNoAudio', 'captureDenied'].includes(error.message) ? error.message : 'captureMicDenied')
      } finally {
        startingRef.current = false
        setStarting(false)
      }
    },
    mic: async (on) => {
      // In the desktop app the service records the microphone: the page, which may have
      // been reloaded during the meeting, only says whether to.
      if (window.__DEBAN_DESKTOP__ === true) { await post('/meeting/mic', { on }); return }
      const active = capture.current
      if (!active) {
        // In the app the service holds the sound, also for a meeting this window
        // did not start: a connected app's, or one from before a reload.
        if (window.__DEBAN_DESKTOP__ === true) await post('/meeting/mic', { on })
        return
      }
      try {
        if (on) await active.enableMic(() => { setMicLost(true); void post('/meeting/mic', { on: false }) })
        else active.disableMic()
        setMicLost(false)
        if (capture.current === active) await post('/meeting/mic', { on })
      } catch {
        if (on) setMicLost(true)
        flash('captureMicDenied')
      }
    },
    end: async () => {
      if (await modal.confirm({ title: T('end').replace('■ ', ''), message: T('endConfirm'), danger: true, okText: T('end').replace('■ ', '') })) {
        await capture.current?.stop()
        capture.current = null
        startMeetingRef.current = null
        await post('/meeting/end')
      }
    },
  }

  useEffect(() => {
    const asking = (e) => setAskingSound(!!e.detail)
    window.addEventListener('deban-asking-sound', asking)
    return () => window.removeEventListener('deban-asking-sound', asking)
  }, [])

  useEffect(() => {
    if (!sound.computer || !macBridge()) return
    macBridge().postMessage('status').then((value) => setScreenGranted(!!value?.screenGranted)).catch(() => {})
  }, [sound.computer])

  useEffect(() => {
    const closeCapture = () => {
      // The desktop app records in the service, so reloading its page ends nothing.
      if (window.__DEBAN_DESKTOP__ === true) return
      capture.current?.close()
      const mid = startMeetingRef.current
      if (mid) authFetch(`/api/meeting/${mid}/capture-ended`, { method: 'POST', keepalive: true }).catch(() => {})
    }
    window.addEventListener('pagehide', closeCapture)
    return () => {
      window.removeEventListener('pagehide', closeCapture)
      closeCapture()
      clearTimeout(toastTimer.current)
    }
  }, [])

  const recordingOff = recordingOffKey(mode, roomStop)
  const statusText = conn === 'dead' ? T('disconnected')
    : conn === 'connecting' ? T('connecting')
    : recordingOff ? T(recordingOff)
    : mode === 'recording' ? T('listening') : mode === 'paused' ? (pausedByApp ? connectorText(getUiLang(), 'conPaused') : T('paused')) : T('idle')
  const pillCls = conn === 'dead' || !ready || recordingOff ? 'warn' : mode === 'recording' ? 'rec' : ''
  // Whether a microphone stays connected through a pause, which the system goes on showing.
  const micKept = micOn && !sound.microphone && !micProblem && !micLost

  // In a narrow window the side bar and the topics column start put away, and one at a
  // time is opened.
  const narrow = useNarrow()
  const [openSide, setOpenSide] = useState('')  // '', 'nav' or 'topics'
  useEffect(() => setOpenSide(''), [narrow])
  const navShut = narrow && openSide !== 'nav'
  const toggleNav = () => setOpenSide((side) => side === 'nav' ? '' : 'nav')

  if (bootError?.code === 'backup_failed') return <BackupFailedScreen error={bootError} />
  if (copying != null) return <CopyingScreen since={copying} />
  if (bootError) return (
    <div className="startup-error"><div className="fatal-card">
      <div className="fatal-title">{T('fatalTitle')}</div>
      <p className="fatal-msg">{T(bootError.damaged ? 'fatalDamaged' : bootError.code === 'db_too_new' ? 'fatalDbTooNew' : bootError.code === 'db_error' ? 'fatalDbError' : 'fatalGeneric')}</p>
      <pre className="fatal-detail">{bootError.detail}</pre>
      <div className="fatal-actions">
        <button className="primary" onClick={() => window.location.reload()}>{T('fatalRetry')}</button>
        {bootError.damaged && <button className="ghost" data-action="open-data-folder" onClick={() => post('/boot/open-data-folder', {})}>{T('openDataFolder')}</button>}
      </div>
      <div className="hint">{T('fatalLogHint')}</div>
    </div></div>
  )
  // Never in place of a meeting that is being recorded, whatever the answer about
  // the first run was: it must stay in sight, with the button that ends it.
  if (desktopOnboarding === null && mode === 'idle') return null
  if (desktopOnboarding && mode === 'idle') return <DesktopOnboarding onDone={async () => {
    const result = await post('/desktop/onboarding', {})
    if (result?.completed) setDesktopOnboarding(false)
  }} />
  const said = soundHint(soundNotice, macBridge() ? 'mac' : window.__DEBAN_DESKTOP__ === true ? 'windows' : 'browser')
  const onLive = view === 'live' && mode !== 'idle'
  const onMeetings = view === 'meetings' || (view === 'live' && mode === 'idle')
  const alertCard = currentIv && view === 'live'
    ? <InterventionCard iv={currentIv} utts={utts} onClose={() => setCurrentIv(null)} />
    : null
  const navButton = narrow ? (
    <button type="button" className="nav-toggle" onClick={toggleNav} title={navShut ? T('showNav') : T('hideNav')}
            aria-label={navShut ? T('showNav') : T('hideNav')} aria-expanded={!navShut}>
      <IcPanelL size={17} />
    </button>
  ) : null
  // Said beside the record button only while something is not as usual.
  const usual = conn === 'ok' && ready && !recordingOff
  const statusPill = (
    <span className={'statuspill ' + pillCls}>
      <span className="dot" />{!ready && conn === 'ok' ? (modelsWaiting ? connectorText(getUiLang(), 'conModelShort') : T(asrError ? 'modelFailedShort' : 'modelLoading')) : statusText}
      {!ready && modelProg && <span className="pill-bar" title={`${Math.round(modelProg.done / 1e6)} / ${Math.round(modelProg.total / 1e6)} MB`}><span style={{ width: `${Math.min(100, Math.round(modelProg.done / modelProg.total * 100))}%` }} /></span>}
    </span>
  )
  return (
    <div className={'shell' + (navShut ? ' nav-hidden' : '')}>
      <aside className="sidenav">
        <div className="logo"><div className="mark"><img src="/icon-mark.png" alt="Deban" /></div></div>
        <nav>
          {NAV.map(([v, Ic, name]) => {
            const on = view === v || (v === 'meetings' && view === 'live')
            return (
              <button key={v} className={'navlink' + (on ? ' on' : '')} title={T(name)} aria-label={T(name)} aria-current={on ? 'page' : undefined}
                      onClick={() => { setView(v); setOpenSide(''); if (v === 'meetings') setHomeTick((t) => t + 1) }}>
                <Ic size={19} /><span className="lbl">{T(name)}</span>
                {v === 'meetings' && ivs.length > 0 && mode !== 'idle' ? <span className="badge">{ivs.length}</span>
                  : v === 'meetings' && mode !== 'idle' ? <span className="nav-rec" /> : null}
              </button>
            )
          })}
        </nav>
        <div className="nav-foot">
          <button className="navlink" onClick={() => { setSettingsTab(null); setSettingsOpen(true) }} aria-label={T('settings')} title={T('settings')}>
            <IcSettings size={19} /><span className="lbl">{T('settings')}</span>
          </button>
        </div>
      </aside>
      <div className="main">
        {!onLive && !onMeetings && (
          <header className="pagebar">
            {navButton}
            <h2>{T(view)}</h2>
            <span style={{ flex: 1 }} />
            {mode === 'paused' && pausedByApp && <button className="primary resume-app-pause" onClick={() => void post('/meeting/resume')}>{T('resume')}</button>}
            {statusPill}
          </header>
        )}
        <main className="view">
          {unsaved > 0 && <div className="live-notice warn" role="alert" data-notice="unsaved">{T('unsavedBanner', unsaved)}
            {' '}<button data-action="copy-all-text" onClick={copyAllText}>{T('copyAllText')}</button>
          </div>}
          {/* "Still being saved" is not said while lines are waiting to be. */}
          {(roomStop || diskLow) && <div className="live-notice warn" role="alert" data-notice="disk-low" data-reason={roomStop ? (roomStop.at ? 'stopped' : 'not-recorded') : mode === 'idle' ? 'before' : 'low'}>
            {roomStop ? (roomStop.at ? T('diskRecordingStopped', clock(roomStop.at), stopLine) : T('diskNotRecording', stopLine))
              : T(mode === 'idle' ? 'diskLowIdle' : 'diskLow', stopLine)}
            {roomStop?.saved && <>{' '}{T('diskRecordedSaved')}</>}
            {unsaved === 0 && mode !== 'idle' && <>{' '}{T('diskTextSaved')}</>}
          </div>}
          {mode === 'paused' && view === 'live' && <div className="live-notice" role="status" data-notice="paused">
            {T('pausedNote')}{micKept && T('pausedNoteMic')}
          </div>}
          {locked && <div className="live-notice" role="alert" data-notice="locked">{T('accessRefused')}</div>}
          {notSaved && <div className="live-notice warn" role="alert" data-notice="not-saved" data-reason={notSaved}>
            {notSaved === 'in_copy' ? T('unrecoveredBanner', 1) : notSaved === 'in_copy_part' ? T('copyPartBanner') : notSaved === 'held' ? T('recordingHeldBanner') : notSaved === 'saved_up_to' ? T('recordingSavedUpTo', clock(savedUpTo)) : T(`ended_${notSaved}`)}
            {' '}<button className="ghost" onClick={() => { setNotSaved(''); void post('/recording-warning/seen', {}) }} aria-label={T('close')}><IcX size={13} /></button>
          </div>}
          {warning && <div className="live-notice warn" role="alert" data-notice="ended-early" data-reason={warning}>
            {T(`ended_${warning}`)}
            {warning !== 'stalled' && warning !== 'not_saved' && macBridge() && <>{' '}<button onClick={() => openScreenRecordingSettings().catch(() => flash('desktopPermissionError'))}>{T('openSystemSettings')}</button></>}
            {' '}<button className="ghost" onClick={() => setWarning(null)} aria-label={T('close')}><IcX size={13} /></button>
          </div>}
          {modelsWaiting && <div className="live-notice" data-notice="models-waiting">{connectorText(getUiLang(), 'conModelWait')}
            {' '}<button onClick={() => post('/models/prepare', {})}>{connectorText(getUiLang(), 'conModelFetch')}</button>
          </div>}
          {asrError && <div className="live-notice" role="alert" data-notice="model-failed" data-reason={asrReason}>{T(modelFailedKey(asrReason))}
            {' '}<button onClick={async () => { setAsrError(''); await post('/models/prepare', {}) }}>{T('fatalRetry')}</button>
          </div>}
          {voiceAltered && <div className="live-notice warn" role="alert" data-notice="voice-model-altered">{T('voiceModelAltered')}
            {' '}<button onClick={() => post('/models/prepare', {})}>{connectorText(getUiLang(), 'conModelFetch')}</button>
          </div>}
          {archiving && <div className="live-notice" role="status" data-notice="archiving">{T('archiving')}</div>}
          {tidying && <div className="live-notice" role="status" data-notice="tidying">{T('tidying')}</div>}
          {undeleted > 0 && <div className="live-notice" role="status" data-notice="undeleted">{T('undeletedBanner', undeleted)}</div>}
          {copyStopped && <div className="live-notice warn" role="status" data-notice="copy-stopped">{T('copyStoppedBanner')}</div>}
          {unrecovered > 0 && <div className="live-notice warn" role="status" data-notice="unrecovered">{T('unrecoveredBanner', unrecovered)}</div>}
          {askingSound && <div className="live-notice warn" role="alert" data-notice="asking-sound">{T('sound_asking_first')}</div>}
          {sound.computer && <div className="live-notice warn" role="alert" data-notice="computer-sound" data-reason={sound.computer}>
            {/* "Only your microphone is recorded" is not said where it is not. */}
            {/* "stuck" reads like "lost": it is still being tried, and screen recording is offered too. */}
            {T(`sound_computer_${sound.computer === 'stuck' ? 'lost' : sound.computer}${(sound.microphone || !micOn) && !['unsure', 'silent', 'reconnecting', 'still_silent'].includes(sound.computer) ? '_alone' : ''}`)}
            {['denied', 'unsure', 'still_silent'].includes(sound.computer) && macBridge() && <>{' '}<button onClick={() => openScreenRecordingSettings().catch(() => flash('desktopPermissionError'))}>{T('openSystemSettings')}</button></>}
            {/* Only for someone who gave screen recording already, and only by their own press. */}
            {['denied', 'unsure', 'stuck', 'still_silent'].includes(sound.computer) && screenGranted && macBridge() && <>{' '}<button data-action="old-way" onClick={() => macBridge().postMessage('useScreenAudio').catch(() => flash('desktopPermissionError'))}>{T('useScreenAudio')}</button></>}
          </div>}
          {/* With the lid shut over it, the microphone's permission is not the matter. */}
          {sound.microphone && soundNotice !== 'lid_closed' && <div className="live-notice warn" role="alert" data-notice="microphone-sound">
            {T('sound_microphone')}
            {macBridge() && <>{' '}<button onClick={() => macBridge().postMessage('micSettings').catch(() => flash('desktopPermissionError'))}>{T('openSystemSettings')}</button></>}
          </div>}
          {said && <div className={'live-notice' + (['lid_closed', 'mic_silent'].includes(soundNotice) ? ' warn' : '')} role="status" data-notice="sound-hint" data-reason={soundNotice}>
            {T(said.text)}{said.check && <>{' '}{T(said.check)}</>}
          </div>}
          {recLost.map((m) => (
            <div key={m.id} className="live-notice warn" role="alert" data-notice="recording-lost">
              {m.title && <strong>{m.title} · </strong>}{T(m.held ? 'recordingHeldBanner' : m.text ? 'recordingLostTextKept' : 'recordingLost')}
              {' '}<button className="ghost" onClick={() => dismissRecLost(m.id)} aria-label={T('close')}><IcX size={13} /></button>
            </div>
          ))}
          {aiPending && <div className="live-notice">{T('aiNoticePending')}
            {' '}<button onClick={showAiNotice}>{T('aiNoticeShow')}</button>
          </div>}
          {onLive && (
            <Live narrow={narrow} topicsOpen={openSide === 'topics'} openTopics={(open) => setOpenSide(open ? 'topics' : '')}
                  aiPending={aiPending} recordingOff={!!recordingOff} mode={mode} startedAt={startedAt} meetingId={meetingId} ctl={ctl} utts={utts}
                  rosterTick={rosterTick} micOn={micOn} pauses={pauses} rosterLocked={rosterLocked} suggests={suggests} llmOn={llmOn} llmError={llmError} alertMissed={alertMissed} translationMissed={translationMissed}
                  thinkLess={thinkLess} llmLocal={llmLocal} micProblem={micProblem || (micLost ? 'unavailable' : null)}
                  micSaid={!!sound.microphone || soundNotice === 'lid_closed'}
                  topics={topics} ivs={ivs} onRenamed={onRenamed}
                  liveTitle={liveTitle} onTitle={setLiveTitle} status={usual && mode === 'recording' ? '' : statusText} statusWarn={pillCls === 'warn'}
                  card={narrow && alertCard ? <div className="iv-dock inline">{alertCard}</div> : null}
                  pausedByApp={pausedByApp} navButton={navButton} showIv={(iv) => setCurrentIv(iv)} />
          )}
          {onMeetings && (
            <Meetings mode={mode} paused={mode === 'paused'} histTick={histTick} homeTick={homeTick} openId={openId} onOpened={() => setOpenId(null)}
                      openIv={openIv} onOpenedIv={() => setOpenIv(null)} summarizing={summarizing} onRenamed={onRenamed}
                      ctl={ctl} onShowLive={() => setView('live')} navButton={navButton}
                      llmOn={llmOn} llmError={llmError} llmLocal={llmLocal} aiPending={aiPending}
                      status={usual && !(mode === 'paused' && pausedByApp) ? null : (
                        <div className="m-status">
                          {!usual && statusPill}
                          {mode === 'paused' && pausedByApp && <button className="primary resume-app-pause" onClick={() => void post('/meeting/resume')}>{T('resume')}</button>}
                        </div>
                      )} />
          )}
          {view === 'library' && <Library />}
          {view === 'people' && <People />}
          {settingsOpen && (
            <>
              {/* Under a connector card (117), so that what asks for the person is seen and answered with Settings open. */}
              <div className="iv-backdrop" style={{ zIndex: 115 }} onClick={() => setSettingsOpen(false)} />
              <div className="modal settings-dialog" onKeyDown={(e) => { if (e.key === 'Escape' && !isImeKey(e)) setSettingsOpen(false) }}>
                <div className="m-title settings-dialog-title">{T('settings')}<button className="drawer-x" onClick={() => setSettingsOpen(false)} aria-label={T('close')}><IcX size={15} /></button></div>
                <div className="m-body settings-body"><Settings mode={mode} llmOn={llmOn} initialTab={settingsTab} /></div>
              </div>
            </>
          )}
        </main>
      </div>
      {quitting && (
        <div className="quit-wait" role="alertdialog" aria-label={T('quitWaitTitle')} data-notice="quitting">
          <div className="modal">
            <div className="m-title">{T('quitWaitTitle')}</div>
            <div className="m-msg" role="status">{unfinished > 0 ? T('quitWaitLeft', unfinished) : T('quitWaitSaving')}</div>
            {unfinished > 0 && <div className="m-btns">
              {unsaved > 0 && <button data-action="copy-all-text" onClick={copyAllText}>{T('copyAllText')}</button>}
              <button onClick={() => post('/quit-now')}>{T('quitNow')}</button>
            </div>}
          </div>
        </div>
      )}
      {textByHand && (
        <div className="copy-by-hand" role="dialog" aria-label={T('copyAllText')}>
          <div className="modal">
            <div className="m-msg">{T('copyByHand')}</div>
            <textarea readOnly rows={12} value={textByHand} autoFocus onFocus={(e) => e.target.select()} />
            <div className="m-btns"><button onClick={() => setTextByHand('')}>{T('close')}</button></div>
          </div>
        </div>
      )}
      {toast && <div className="toast">{toast}</div>}
      <ModalHost />
      <TooltipHost />
      {/* In a narrow window the card has its own room under the captions, inside the page; it lies over nothing. */}
      {alertCard && !(narrow && onLive) && <IvDock resetKey={currentIv.iv_id}>{alertCard}</IvDock>}
    </div>
  )
}
