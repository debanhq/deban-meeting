import collections
import datetime
import itertools
import json
import re
import logging
import os
import queue
import sqlite3
import sys
import threading
import time

import numpy as np

from . import answers, config, consent, db, disk_room, erase, erased_files, explain, localization, meetings, models, native_text, partial_audio, shell, simplified, sound_watch, titles, trash, upgrade_backup
from .asr import ASR, GREETING_RE as _GREETING_RE, STOCK_RE as _STOCK_RE
from .audio.base import SAMPLE_RATE
from .context import glossary
from .engine.rules import RuleEngine
from .engine.reasoning import ReasoningEngine, alerts_wanted, out_name, tr_name
from .events import bus
from .llm import LLM, LLMUnavailable
from .logging_setup import describe, remove_old_logs
from .recorder import Recorder
from .speakers import SpeakerStore, NOBODY, SELF, SPK_MIN_DUR, UNSURE

MIC_MIN_DUR = 1.0
MIC_NO_SPEECH_MAX = 0.5
MIC_LOGPROB_MIN = -1.0
SELF_GATE_MIN_N = 5
SELF_GATE_SIM = 0.30
ECHO_OVERLAP = 0.65
ECHO_TEXT_SIM = 0.6
CONTRIB_THROTTLE_SEC = 10
CONTRIB_QUIET_SEC = 45
LANG_NAMES = {"ja": "Japanese", "zh": "Chinese", "en": "English"}
from .vad import ChannelVAD, preload as preload_vad

log = logging.getLogger("pipeline")
levels_log = logging.getLogger("audio.levels")  # how loud each channel was: numbers only

_F = (r"うん+|うーん|はい|ええ+|えっ?と|あ+ー*|えー+|ん+ー*|ふー?ん|なるほど|そう+|まあ|まぁ|"
      r"お+ー*|え+|ね|はー+|へー+|ほー+|いや|なんか|あの+|その|えっ|おっ|おう|ええと|はいはい|な+あ+な*|あら+|"
      r"嗯+|哦+|噢+|啊+|呃+|唉|欸|额|唔|喂|好的?|对|嗨|OK|ok|Okay|okay|[Yy]eah|[Yy]es|[Nn]o|[Uu]m+|[Uu]h+|[Uu]h[- ]?huh|[MmHh]m+")
FILLER_RE = re.compile(
    r"^[\s、。，,.!?！？~ー〜…・]*"
    rf"(?:(?:{_F})[\s、。，,.!?！？ー〜…・]*)+$")
FILLER_MAX_DUR = 4.0
GREETING_GRACE_SEC = 180
NOISE_MAX_CHARS = 20
HIRA_ONLY_MAX = 3
SOUND_FLOOR = sound_watch.HEARD_FLOOR  # a sample above this is sound from the computer, not silence
LID_SEC = 2.0  # how often the lid and the microphone in use are looked at
# Failures a model that thinks for a long time produces: worth naming the switch for.
SLOW_ANSWER = {"timeout", "no_usable_answer", "empty_response", "invalid_response"}

_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")


def usable_kw(k: str) -> bool:
    k = (k or "").strip()
    return len(k) >= (2 if _CJK_RE.search(k) else 3)


def fix_ok(orig: str, fixed: str) -> bool:
    import difflib
    if not fixed or fixed == orig:
        return False
    return difflib.SequenceMatcher(None, orig, fixed).ratio() >= 0.6

TRANSLATE_SYS_TMPL = (
    "You are a professional meeting interpreter. Given a speech recognition transcript, "
    "use the context and glossary to correct obvious recognition errors in the original language. "
    "Keep uncertain text unchanged. Translate naturally into {out}, preserving proper nouns. "
    'Return only JSON: {{"src": "corrected original", "out": "translation"}}')

SUMMARY_SYS_TMPL = (
    "Summarize this meeting transcript. Each utterance has a speaker and a #number. "
    "Infer meaning from context. The meeting language is {src}; write title and points in {out}. "
    'Return JSON: {{"merge_with_prev": true or false, "title": "short topic title", '
    '"points": [{{"text": "key point", "uid": supporting utterance number}}], '
    '"fixes": [{{"id": utterance number, "text": "corrected original"}}], '
    '"noise": [utterance numbers]}}. '
    "Merge with the previous topic only when this is clearly a continuation, covering both topics. "
    "Otherwise summarize only this segment. Give one to five points and identify speakers when useful. "
    "Use transcript or previous topic numbers as uid, or null if uncertain. "
    "Include fixes only for unambiguous recognition errors. Mark only short, obvious hallucinations as noise; "
    "keep normal responses. Use empty arrays when there are no fixes or noise.")

FINAL_SYS_TMPL = (
    "Summarize the completed meeting using its topics and numbered transcript, in {out}. "
    'Return JSON: {{"summary": [{{"text": "key point", "uid": supporting utterance number}}], '
    '"decisions": [{{"text": "explicit decision", "uid": utterance number}}], '
    '"todos": [{{"text": "action and deadline", "owner": "me, speaker name, or empty", "uid": utterance number}}], '
    '"title": "what the meeting was about"}}. '
    "Write title in {title_lang}: the subject itself, very short (about 12 characters in Chinese or Japanese, "
    "at most 6 words in English), with no date, no speaker labels and no general words such as meeting, minutes or summary. "
    "Provide three to eight summary points covering conclusions and disagreements. "
    "Include only explicit decisions and action items, using empty arrays when absent. "
    "Use speaker names from the transcript for owners and me for the user. "
    "Leave owner empty when unclear. Use only utterance numbers present in the transcript.")

REFINE_TOPICS_SYS_TMPL = (
    "Organize these chronological meeting topics. Merge only adjacent segments clearly about the same issue. "
    "Remove segments without meaningful information. Rewrite concise titles and points in {out}. "
    'Return JSON: {{"topics": [{{"ids": [original topic ids], "title": "...", '
    '"points": [{{"text": "...", "uid": supporting utterance number or null}}]}}]}}. '
    "Preserve chronological order and keep most segments separate. "
    "Do not include removed IDs. Preserve cited utterance numbers where possible.")


def _norm_points(data, valid_uids):
    out = []
    for p in answers.entries(data, "points"):
        p = answers.entry(p, "points[]")
        text = answers.text(p, "text").strip()
        src = answers.text(p, "src").strip()
        try:
            uid = int(str(p.get("uid") or "0").lstrip("#") or 0)
        except Exception:
            uid = None
        item = {"text": text, "uid": uid if uid in valid_uids else None}
        if src and src != text:
            item["src"] = src
        out.append(item)
    return [p for p in out if p["text"]]


TITLE_MAX = 40


def _clean_title(title, fallback=""):
    t = re.sub(r"[（(]\s*#\d+(?:\s*[,、，]\s*#?\d+)*\s*[)）]", "", str(title or "")).strip(" 　:：;；。.,、")
    if len(t) > TITLE_MAX:
        head = re.split(r"[:：]", t, 1)[0].strip()
        if 2 <= len(head) <= TITLE_MAX:
            return head
        if fallback and len(fallback) <= TITLE_MAX:
            return fallback
        cut = re.split(r"[；;。！？!?]", t, 1)[0].strip()
        t = cut if 2 <= len(cut) <= TITLE_MAX else t[:TITLE_MAX - 1] + "…"
    return t


def _pts_line(pts, with_uid=False):
    return "；".join(
        f"{meetings.pt_text(p)} (#{p['uid']})"
        if with_uid and isinstance(p, dict) and p.get("uid") else meetings.pt_text(p)
        for p in pts)


class Pipeline:
    def __init__(self):
        self.state = "idle"
        self.meeting_id = None
        self.meeting_started = None
        self.roster = set()
        self.cur_max_spk = 0
        self.recent = []
        self.topic_buffer = []
        self.last_topic = None
        self.cur_record = False
        self.cur_translate = True
        self.cur_mic = bool(config.get("mic_enabled"))
        self.vads = {}
        self.series_digest = ""
        self.live_embs = {}
        self.bind_backup = {}
        self.anon_seq = {}
        self.suggest_votes = {}
        self.suggest_done = set()
        self.archiving_ids = set()
        self.written = {}  # ended meeting -> set once its recording is written
        self.recognised = {}  # ended meeting -> set once its last lines are in the database
        self.recording_lost = set()  # ended meetings whose recording could not be written
        self.recording_short = set()  # or had too little sound for one to be written
        self.lines_dropped = set()  # meetings with speech that failed on its way to a line
        self.recording_notices = {}  # meeting -> what the window says about its lost recording
        self.quitting = False
        self._quit_lock = threading.Lock()
        self._ai_check = None
        self.meeting_terms = []
        self.meeting_rules = []
        self.last_contrib_eval = 0.0
        self.last_contrib_shown = 0.0
        self.last_mem_eval = 0.0
        self.win = {}
        self.last_engine_at = 0.0
        self.scan_pending = 0
        self.cur_unknown = 0
        self.live_since = None
        self.cur_brief = ""
        self.last_utt_time = None
        self.ended_ctx = {}
        self._pause_started = None
        self._pauses = []  # (when gone on, how long it was) of the meeting's pauses
        self.cur_auto_end = True
        self.roster_locked = False
        self.last_activity = None
        self.lock = threading.Lock()

        self.llm = LLM()
        self.speakers = SpeakerStore()
        self.asr = ASR(glossary.load())
        self.rules = RuleEngine()
        self.reasoning = ReasoningEngine(self.llm, self.speakers)
        self.reasoning.disp = self.disp
        self.recorder = Recorder()
        self.recorder.changed = lambda: self._pub_state()
        self.recorder.write_failed = lambda: self.look_at_room.set()
        self.unrecovered_ids = set()  # meetings whose sound could not be recovered at this start
        self.recordings_lost = {}     # meeting -> True if the copy cannot give the whole recording back
        self.told_in_part = set()     # unrecovered at this start and said on their own, not counted
        self.unsaved_recording = None  # the window has yet to be told about one of those
        self.sound_now = {"computer": "", "microphone": ""}  # what the running meeting is not getting
        self.others_playing = None    # another program sending sound out; None: the capture does not say
        # meeting -> [(when, whether the computer's sound is known to be had from then on)]
        self.confirmations = {}
        self.sound_gaps = {}          # meeting -> why some of its sound was not recorded
        self.silent_said = set()      # meetings already told their computer's sound may be only zeros
        self.mic_absent = False       # the capture has no microphone to give, wanted or not
        self.sound_trouble = None     # told (meeting, word): for a meeting with no window on screen
        self.lines_saved = None       # told when lines that waited for the database are in it
        self.room_low = False         # less room than disk_room.STOP_LINE is left
        self.room_stop = None         # the running meeting's sound is not recorded for that: {"at": since when, or None}
        self.halted = {}              # meeting -> a recording stopped or not written for room, held until it fits
        self.held_deleted = set()     # of those, the ones whose meeting is in Recently deleted
        self.recording_written_late = None  # told when a held recording of an ended meeting has been written
        self.unlisted = collections.deque()  # recordings written that the database would not list
        self.stops_to_note = {}       # meeting -> when its recording stopped, until the database has it
        self.quit_writes_held = False  # quitting has taken over the writing of held recordings
        self.labels_of = {}           # ended meeting -> the numbers its unnamed voices had on screen
        self.look_at_room = threading.Event()  # now, not at the next turn: a write of sound failed
        self._shell_lock = threading.Lock()
        self._shell_word = "idle"  # what the Mac app was last told
        self._shell_language = ""  # and the language of its menu bar

        self.transcribe_q = queue.Queue()
        self.segments_left = 0  # handed to recognition and not yet through it
        self._counted_as_waiting = False
        self._left_lock = threading.Lock()
        self.unsaved = collections.deque()  # lines the database would not take, oldest first
        self._unsaved_lock = threading.RLock()  # one thread at a time writes those down
        self._unsaved_numbers = itertools.count(1)
        self._save_again_at = 0.0
        self.hurried = threading.Event()  # quit now, without what is not yet written
        self.unattended = False  # the app vanished, so there is nobody to ask
        self.vanished_at = None  # when that was
        self.on_waiting = None  # told once how much quitting is waiting for
        self.translate_q = queue.Queue()
        self.engine_q = queue.Queue()
        self.alert_missed_told = set()  # meetings already told that an alert may be missing, and why
        self.capture_seen = None
        self.native_capture_stop = None
        self.native_capture_hold = None
        self.sys_heard = False  # whether this meeting has had any sound from the computer
        self.sound = sound_watch.SoundWatch()  # levels and time of the running meeting's sound
        self.sound_notice = None    # the one sentence about it that is most worth saying now
        self._notice_logged = None
        self.lid_reader = None      # whether the lid is shut over the microphone in use (Mac app)
        self.lid_closed = False
        self._lid_looked = 0.0
        self._sound_watching = False
        self.mic_problem = None  # why the user's own voice is not being recorded: "denied", "unavailable"
        self.mic_seen = None  # when the last microphone frame came in (desktop capture)
        self.mic_since = 0.0  # since when frames are to be expected
        self.summarizing = set()  # meetings whose summary is being made again
        self._model_lock = threading.Lock()
        self.asr_error = ""
        self.asr_error_reason = ""  # "download" or "load"; empty where it cannot be told
        self.ready = False
        self.asr_loading = False
        self.downloads_held = False  # started for the plugin: nothing is fetched until a click
        self.models_waiting = False  # and there is something to fetch
        self.speaker_recognition_ready = False
        self.speaker_recognition_error = ""
        self.speaker_model_altered = False  # its files are not what they should be: until asked for again
        self.boot_error = None
        self._retry_lock = threading.Lock()
        self.upgrading_since = None  # while the copy of earlier data is being made
        self.tidying = False  # rewriting the database once; it can take minutes

    def boot(self):
        self._watch_sound()
        self._ai_check = threading.Thread(target=self.llm.verify_saved, daemon=True)
        self._ai_check.start()
        threading.Thread(target=self._boot_guarded, daemon=True).start()

    def _keep_earlier_data(self):
        """True once there is a copy; until then nothing is read or changed."""
        self.upgrading_since = time.time()
        try:
            self._pub_state()
            if not upgrade_backup.attempt():
                upgrade_backup.report(log)
                return False
            # What waited for the copy.
            config.reload()
            self.cur_mic = bool(config.get("mic_enabled"))
            self.speakers.reload()
            self.speakers._load_self()
            remove_old_logs()
            upgrade_backup.report(log)  # after the old logs have gone
        finally:
            self.upgrading_since = None
        self._pub_state()
        return True

    def retry_after_backup_failed(self):
        with self._retry_lock:
            if (self.boot_error or {}).get("code") != "backup_failed":
                return
            try:
                copied = self._keep_earlier_data()
            except Exception as e:  # copied, and then the data could not be opened
                self._start_up_failed(e)
                return
            if not copied:
                self.boot_error.update(reason=upgrade_backup.failure.reason, need=upgrade_backup.failure.need)
                return
            self.boot_error = None
            self.boot()

    def _start_up_failed(self, e):
        log.exception("boot failed")
        self.boot_error = {"code": db.classify_error(e), "detail": str(e)[:300]}
        if isinstance(e, upgrade_backup.BackupFailed):
            self.boot_error.update(reason=e.reason, need=e.need)
        elif upgrade_backup.data_is_damaged():
            self.boot_error["damaged"] = True
        self.asr_loading = False
        try:
            self._pub_state()
            bus.publish({"type": "fatal", **self.boot_error}, store=False)
        except Exception:
            pass

    def _boot_guarded(self):
        try:
            if upgrade_backup.waiting and not self._keep_earlier_data():
                raise upgrade_backup.failure
            self._boot()
        except Exception as e:
            self._start_up_failed(e)

    def _clean_up_once(self):
        if not erase.needs_clean_up():
            return
        # Said first: the database is unavailable while it is rewritten, and the
        # window must not look stuck.
        self.tidying = True
        self._pub_state()
        try:
            erase.clean_up_after_earlier_versions()
        finally:
            self.tidying = False
            self._pub_state()

    def _clear_expired(self, wait=60):
        """Erase what has been in Recently deleted long enough. It holds the
        database for a moment, so not while a meeting runs or is being saved."""
        from . import trash
        while self.state != "idle" or self.archiving_ids:
            time.sleep(wait)
        trash.retry_undeleted()  # a file that was open last time
        trash.purge_expired(store=self.speakers)  # rewrites the index only if it erased
        db.finish_scrub()
        self._pub_state()

    def _close_left_open(self, orphans):
        """Meetings still marked live: Deban went away in the middle of them."""
        held = partial_audio.held()
        for m in db.query("SELECT id, started_at, memo FROM meetings WHERE status='live'"):
            # It was still going when the last line had been said (ts is when a line began),
            # and for as long as what was recorded of it.
            last = db.query_one(
                "SELECT MAX(ts + MAX(0, COALESCE(end_time - start_time, 0))) t FROM utterances WHERE meeting_id=?",
                (m["id"],))
            sound = db.query_one(
                "SELECT MAX(start_off + duration) t FROM audio_segments WHERE meeting_id=?", (m["id"],))
            ended = (last and last["t"]) or m["started_at"]
            if sound and sound["t"]:
                ended = max(ended, m["started_at"] + sound["t"])
            n = db.query_one("SELECT COUNT(*) c FROM utterances WHERE meeting_id=?", (m["id"],))["c"]
            if n == 0 and m["id"] in held:
                # Its only sound is a copy that could not be made into a recording yet: not an empty meeting.
                db.execute("UPDATE meetings SET status='done', ended_at=started_at, duration=0 WHERE id=?", (m["id"],))
                self._name_unnamed(m["id"], m["started_at"], orphan=True)
                continue
            if n == 0 and not (m["memo"] or "").strip() \
                    and not db.query_one("SELECT 1 x FROM audio_segments WHERE meeting_id=?", (m["id"],)):
                links = db.query("SELECT context_id FROM meeting_contexts WHERE meeting_id=?", (m["id"],))
                db.execute("DELETE FROM meetings WHERE id=?", (m["id"],))
                erase.forget_meeting(m["id"], {"meeting_contexts": links}, speakers=self.speakers)
                continue
            self._name_unnamed(m["id"], m["started_at"], orphan=True)
            # A meeting that had ended has both already; one cut off mid-way has neither.
            db.execute("""UPDATE meetings SET status='done', ended_at=COALESCE(ended_at, ?), duration=COALESCE(duration, ?)
                          WHERE id=?""", (ended, ended - m["started_at"], m["id"]))
            orphans.append(m["id"])
            log.info("recovered orphan meeting %s (%d utterances)", m["id"], n)

    def _name_unnamed(self, mid, started, orphan=False, lang=None):
        """A title for a meeting that will not be archived this time, unless it has
        one: the person's, or the one given while quitting, when it had ended properly."""
        if (db.query_one("SELECT title FROM meetings WHERE id=?", (mid,)) or {}).get("title"):
            return
        when = datetime.datetime.fromtimestamp(started)
        plain = self._fallback_title(when, lang=lang)
        default = self._fallback_title(when, orphan=orphan, lang=lang)
        titles.write(mid, *titles.local(mid, when, default, suffix=default[len(plain):]), over=("",))

    def _name_meeting(self, mid, ctx, from_ai):
        """Names a meeting that has ended and returns what it is now called. Read and
        written at once, after the summary: a name the person gave meanwhile stays."""
        try:
            if from_ai:
                titles.write(mid, from_ai, "ai")
            else:
                when = datetime.datetime.fromtimestamp(ctx["started"])
                default = self._fallback_title(when, lang=ctx.get("title_lang"))
                titles.write(mid, *titles.local(mid, when, default), over=("", "auto"))
            return (db.query_one("SELECT title FROM meetings WHERE id=?", (mid,)) or {}).get("title") or ""
        except Exception:  # a title is not worth the summary
            log.exception("could not name meeting %s", mid)
            return ""

    def _if_writable(self, step):
        """A step the app can open without. If the database cannot be written to now,
        a later start does it."""
        try:
            db.carry_on_if_damaged(step)
        except sqlite3.OperationalError as e:
            log.warning("a start-up step was left for later: %s", describe(e))

    def _boot(self):
        orphans = []
        # Before meetings left open are closed: one with sound and no line is kept.
        self._if_writable(lambda: partial_audio.recover(db, self.recorder))
        self.unrecovered_ids = partial_audio.held()
        self._if_writable(self._bring_back_unsaved)
        self._if_writable(lambda: self._close_left_open(orphans))
        self._if_writable(self.speakers.purge_unnamed)
        try:
            self._note_recordings_lost_before(orphans)
        except Exception:
            log.exception("could not look for recordings that were lost")
        try:
            from . import memory as _mem0
            _mem0.backfill_people()
        except Exception:
            log.exception("memory backfill failed")
        from . import trash as _trash
        self._clean_up_once()
        def _trash_loop():
            while True:
                try:
                    p = db.backup()
                    log.info("db backup: %s", p.name)
                except Exception:
                    log.exception("db backup failed")
                try:
                    self._clear_expired()
                except Exception:
                    log.exception("trash purge failed")
                time.sleep(6 * 3600)
        threading.Thread(target=_trash_loop, daemon=True).start()
        from .context import profile as _profile
        threading.Thread(target=lambda: _profile.expand_keywords(self.llm), daemon=True).start()
        threading.Thread(target=self._engine_worker, daemon=True, name="engine-2").start()
        threading.Thread(target=self._translate_worker, daemon=True, name="translate-2").start()
        self.room_low = disk_room.low()  # said before the first meeting is started
        for target in (self._asr_worker, self._translate_worker, self._engine_worker,
                       self._summary_worker, self._auto_end_loop, self._room_loop):
            threading.Thread(target=target, daemon=True).start()
        self.ready = True
        bus.publish({"type": "status", "text": "ready"}, store=False)
        self._pub_state()
        log.info("pipeline ready, llm=%s", self.llm.label)
        self.prepare_models()
        if orphans:
            threading.Thread(target=self._recover_orphans, args=(orphans,), daemon=True).start()

    def prepare_models(self):
        if not self._model_lock.acquire(blocking=False):
            return

        def run():
            try:
                self.asr_error = self.asr_error_reason = ""
                self.models_waiting = bool(self.asr.engine is None and self.downloads_held
                                           and models.needs_fetch(models.WHISPER))
                if self.models_waiting:
                    self._pub_state()
                if self.asr.engine is None and not self.models_waiting:
                    self.asr_loading = True
                    self._pub_state()
                    try:
                        self.asr.warmup()
                        preload_vad()  # still "loading": no meeting can start yet
                    except Exception:
                        self.asr.engine = None
                        log.exception("ASR preparation failed")
                        try:  # what a connected app can act on; said before the failure is
                            self.asr_error_reason = "load" if models.intact(models.WHISPER) else "download"
                        except Exception:
                            log.exception("could not tell why the model is not ready")
                        self.asr_error = "asr_unavailable"
                    finally:
                        self.asr_loading = False
                        self._pub_state()
                # Not fetched for someone who has not agreed to speaker recognition.
                # Agreeing was itself the click for this one (its size is said there): never held.
                self._prepare_speaker_model()
            finally:
                self._model_lock.release()

        threading.Thread(target=run, daemon=True, name="models-prepare").start()

    def _prepare_speaker_model(self):
        if self.speaker_recognition_ready or self.speaker_model_altered or not consent.voiceprint_allowed():
            return
        try:
            self.speakers.load_model()
            self.speaker_recognition_ready = True
            self.speaker_recognition_error = ""
        except models.Altered:
            log.warning("the speaker model's files are not what they should be: it is not used")
            self.speaker_model_altered = True
            self._pub_state()
        except Exception as error:
            self.speaker_recognition_error = str(error)[:300]
            log.exception("Speaker recognition unavailable")
            try:  # a bad file still marked complete would be loaded again every time
                models.intact(models.ECAPA)
            except Exception:
                log.exception("could not check the speaker model's files")

    def ask_for_speaker_model_again(self):
        if self.speaker_model_altered:
            self.speaker_model_altered = False
            self._pub_state()

    def release_downloads(self):
        """A click asked for the models: in the plugin, or in Deban's own window."""
        self.downloads_held = False
        self.models_waiting = False
        if not self.ready:
            return  # still starting: fetched at the end of that

        def after():
            with self._model_lock:  # a try that was held back finishes first
                pass
            self.prepare_models()

        threading.Thread(target=after, daemon=True, name="models-asked").start()

    def model_state(self):
        """For a connected app: where the recognition model stands."""
        if self.can_record:
            return "ready"
        if self.asr_error or self.boot_error:
            return "failed"
        if self.models_waiting:
            return "waiting"
        return "downloading" if self.asr_loading and models.needs_download_now() else "loading"

    def _recover_orphans(self, mids):
        self.archiving_ids.update(mids)  # work in hand from here, also while the connection is checked
        self._pub_state()
        if self._ai_check:
            self._ai_check.join(60)  # asked too early, the connection looks unusable
        if not self.llm.available:
            log.warning("orphan meetings %s: LLM unavailable, skipping summaries", mids)
            self.archiving_ids.difference_update(mids)
            self._pub_state()
            return
        for mid in mids:
            self.archiving_ids.add(mid)
            self._pub_state()
            self.llm.set_meeting_ctx(mid)
            try:
                last = db.query_one("SELECT id, end_ts FROM topics WHERE meeting_id=? ORDER BY id DESC LIMIT 1", (mid,))
                since = (last or {}).get("end_ts") or 0
                tail = db.query("""SELECT id, ts, speaker_id, unsure, text, corrected_text FROM utterances
                                   WHERE meeting_id=? AND ts>? ORDER BY id""", (mid, since))
                buf = [{"uid": u["id"], "ts": u["ts"], "spk": self._spk_of(u), "text": u["corrected_text"] or u["text"]}
                       for u in tail]
                if len(buf) >= 2:
                    try:
                        self._summarize(mid, buf, brief="", last_topic=(last or {}).get("id"))
                    except Exception:
                        log.exception("orphan %s: tail topic failed", mid)
                named = {}
                summary, todos, decisions, summary_error = self._summary_or_reason(mid, "", named)
                prev = db.query_one("SELECT summary, todos, decisions FROM meetings WHERE id=?", (mid,)) or {}
                summary = summary or json.loads(prev.get("summary") or "[]")
                todos = todos or json.loads(prev.get("todos") or "[]")
                decisions = decisions or json.loads(prev.get("decisions") or "[]")
                try:
                    from . import memory as _mem
                    from .context import profile as _prof
                    _mem.extract_from_meeting(mid, self.llm, self.src_lang_name(mid), todos=todos,
                                              self_names=[config.get("self_name") or "", _prof.load().get("name") or "",
                                                          *(config.get("my_names") or [])])
                except Exception:
                    log.exception("orphan %s: memory extraction failed", mid)
                try:
                    self._refine_topics(mid)
                except Exception:
                    log.exception("orphan %s: topic refine failed", mid)
                db.update("meetings", mid, {
                    "language": config.get("src_lang"), "summary": db.to_json(summary), "todos": db.to_json(todos),
                    "decisions": db.to_json(decisions), "summary_error": summary_error})
                if named.get("title"):
                    titles.write(mid, named["title"], "ai")
                title = (db.query_one("SELECT title FROM meetings WHERE id=?", (mid,)) or {}).get("title") or ""
                bus.publish({"type": "meeting_done", "meeting_id": mid, "title": title,
                             "summary_failed": bool(summary_error)}, store=False)
                log.info("orphan meeting %s: summaries recovered (%d points, %d todos)", mid, len(summary), len(todos))
                self._translate_summary_later(mid)
            except Exception:
                log.exception("orphan %s: recovery failed", mid)
            finally:
                self.archiving_ids.discard(mid)
                self._pub_state()
                self.llm.set_meeting_ctx(None)

    def disp(self, spk, mid=None):
        if spk == UNSURE:
            return config.unsure_label()
        if spk == SELF or self.speakers.is_named(spk):
            return self.speakers.name(spk)
        if mid is None or mid == self.meeting_id:
            n = self.anon_seq.get(spk)
            if n is None:
                n = len(self.anon_seq) + 1
                self.anon_seq[spk] = n
                if self.meeting_id:
                    try:
                        db.execute("INSERT OR IGNORE INTO meeting_anon_labels(meeting_id, speaker_id, n) "
                                   "VALUES(?,?,?)", (self.meeting_id, spk, n))
                    except Exception:
                        pass
            return config.anon_label(n)
        row = db.query_one("SELECT n FROM meeting_anon_labels WHERE meeting_id=? AND speaker_id=?",
                           (mid, spk))
        if row:
            return config.anon_label(row['n'])
        nxt = db.query_one("SELECT COALESCE(MAX(n), 0) + 1 AS n FROM meeting_anon_labels "
                           "WHERE meeting_id=?", (mid,))["n"]
        try:
            db.execute("INSERT OR IGNORE INTO meeting_anon_labels(meeting_id, speaker_id, n) "
                       "VALUES(?,?,?)", (mid, spk, nxt))
        except Exception:
            pass
        return config.anon_label(nxt)

    def snapshot(self):
        return {"auto_end": self.cur_auto_end, "roster_locked": self.roster_locked,
                "state": self.state, "meeting_id": self.meeting_id, "paused_by_app": self.paused_by_app,
                **self._sound_at_risk(),
                "ai_notice_pending": self.llm.notice_pending,
                "ready": self.can_record, "asr_loading": self.asr_loading, "asr_error": self.asr_error,
                "asr_error_reason": self.asr_error_reason,
                "models_waiting": self.models_waiting,
                "voice_model_altered": self.speaker_model_altered,
                "boot_error": self.boot_error, "llm_on": self.llm.available, "llm_error": self.llm.check_error,
                "tidying": self.tidying, "upgrading_since": self.upgrading_since,
                "undeleted": erased_files.count(),
                "started_at": self.meeting_started,
                "title": self.live_title(),
                "translate": self.cur_translate, "mic": self.cur_mic,
                "sys_heard": self.sys_heard, "mic_problem": self.mic_problem, "llm_local": self.llm.local,
                "sound_notice": self._choose_notice(),
                "archiving": sorted(self.archiving_ids), "summarizing": sorted(self.summarizing),
                "unsaved": len(self.unsaved), "quitting": self.quitting, "unfinished": self.unfinished(),
                "recording_lost": self._lost_notices(),
                "plugin_lang": config.panel_language(),
                "pauses": [dict(span) for span in self.pause_spans] if self.meeting_id else [],
                "known_speakers": self.speakers.known_names()}

    def start_meeting(self, max_spk=None, context_ids=None, role="", brief="",
                      participants=None, record=None, unknown=0, translate=None,
                      context_prios=None, prev_meeting_id=None, mic=None):
        with self.lock:
            if self.state != "idle" or self.quitting:
                return None
            self.cur_translate = bool(config.get("translate_default")) if translate is None else bool(translate)
            self.cur_mic = bool(config.get("mic_enabled")) if mic is None else bool(mic)
            participants = [int(p) for p in (participants or [])]
            unknown = max(0, int(unknown or 0))
            self.cur_unknown = unknown
            if participants or unknown:
                self.cur_max_spk = len(participants) + unknown
            else:
                self.cur_max_spk = int(max_spk or 0)
            digest = meetings.meeting_digest(prev_meeting_id) if prev_meeting_id else ""
            self.series_digest = digest
            self.cur_record = bool(config.get("record_audio")) if record is None else bool(record)
            try:
                self.meeting_id = db.insert("meetings", db.present("meetings", {
                    "title": "", "started_at": db.now(), "created_at": db.now(),
                    "status": "live", "max_spk": self.cur_max_spk, "role": role or "",
                    "translate_on": int(self.cur_translate),
                    "record_on": int(self.cur_record),  # so that a missing recording can be told apart
                    "prev_meeting_id": prev_meeting_id, "series_digest": digest,
                    "notes": (brief or "").strip()[:2000]}))
                prios = {int(k): v for k, v in (context_prios or {}).items()}
                for cid in list(context_ids or [])[:5]:
                    c = db.query_one("SELECT name FROM contexts WHERE id=?", (cid,))
                    db.insert("meeting_contexts", {"meeting_id": self.meeting_id, "context_id": cid,
                                                   "name": (c or {}).get("name", ""),
                                                   "priority": max(0, min(2, prios.get(cid, 1)))})
                if (brief or "").strip():
                    from .context import files as ctx_files
                    stamp = datetime.datetime.now().strftime("%m-%d %H:%M")
                    row = ctx_files.add_text(f"会议简介 {stamp}", brief.strip())
                    db.insert("meeting_contexts", {"meeting_id": self.meeting_id, "context_id": row["id"],
                                                   "name": row["name"]})
                for pid in participants:
                    db.insert("meeting_participants", {"meeting_id": self.meeting_id, "speaker_id": pid})
            except Exception:  # a full disk: no half-made meeting is left to be taken for a running one
                self._drop_unstarted()
                raise
            self.meeting_started = db.now()
            self._pauses = []
            self.live_since = db.now()
            self.pause_spans = []
            self.title_lang = config.title_language()  # one name for the meeting, whatever is chosen meanwhile
            voiced = {s["id"] for s in self.speakers.list_named() if s["has_voice"]}
            self.roster = {p for p in participants if p in voiced}
            self.recent = []
            self.win = {}
            self.last_engine_at = time.time()
            self.scan_pending = 0
            self.live_embs = {}
            self.bind_backup = {}
            self.anon_seq = {}
            self.suggest_votes = {}
            self.suggest_done = set()
            self.speakers.pending_new = []
            self.topic_buffer = []
            self.last_topic = None
            self.cur_auto_end = float(config.get("auto_end_min") or 0) > 0
            self.roster_locked = bool(participants or unknown)
            self.last_activity = db.now()
            self.cur_brief = (brief or "").strip()
            self.meeting_terms = []
            self.meeting_rules = []
            self.state = "recording"
            self.capture_seen = None  # a slow start is not audio that stopped coming
            self.sound_now = {"computer": "", "microphone": ""}
            self.others_playing = None    # not yet said by the capture
            self.confirmations[self.meeting_id] = [(time.time(), not self._capture_says_whether_confirmed())]
            for old in list(self.confirmations)[:-8]:
                del self.confirmations[old]
            self.mic_absent = False
            self.sys_heard = False
            self.mic_problem = None
            self._pause_mark(False)
            self.sound.start()
            self._look_at_lid()
            self.mic_seen = None
            self.mic_since = time.monotonic()
            self.vads = {channel: ChannelVAD(channel, self._on_segment, lambda: self.state == "recording")
                         for channel in ("sys", "mic")}
            bus.clear_history()
            self.asr.set_glossary(glossary.load())
            threading.Thread(target=self._extract_meeting_terms,
                             args=(self.meeting_id,), daemon=True).start()
            self.reasoning.lane_bumps, self.reasoning.lane_bias = self._adaptive_bumps()
            self.reasoning.reset_meeting()
            # Below the stop line this meeting is not recorded; the setting stays as it is.
            self.room_low = disk_room.low()
            self.room_stop = {"at": None} if self.cur_record and self.room_low else None
            if self.room_stop:
                self.recorder.unprotected = False
                log.warning("meeting %s is not recorded: little space left", self.meeting_id)
            elif self.cur_record:
                self.recorder.start(self.meeting_id, db.query_one(
                    "SELECT uuid FROM meetings WHERE id=?", (self.meeting_id,))["uuid"])
            if self.cur_record:  # also when the recorder takes nothing
                self._native_record_anchor = time.monotonic()
                self._native_record_offset = 0
                self._native_record_samples = {"sys": 0, "mic": 0}
            self.capture_seen = self.mic_since = time.monotonic()
        self.tell_shell()
        log.info("meeting %s started: participants=%s unknown=%s cap=%s locked=%s",
                 self.meeting_id, participants, unknown, self.cur_max_spk, self.roster_locked)
        self._pub_state()
        bus.publish({"type": "reset"}, store=False)
        return self.meeting_id

    def _drop_unstarted(self):
        mid, self.meeting_id = self.meeting_id, None
        if mid is None:
            return
        try:
            db.execute("DELETE FROM meetings WHERE id=?", (mid,))
        except Exception:
            log.exception("a meeting that did not start is still listed")

    # --- the room left on the disk ---

    # Writing a held recording must leave this much for the text.
    PART_LEAVES = 50 * 1000 * 1000
    # A held recording whose write failed is tried again after this long, or
    # sooner once this much more room is free.
    RETRY_SEC = 30.0
    RETRY_ROOM = 10 * 1000 * 1000

    def _room_loop(self):
        while True:
            try:
                self.check_room()
            except Exception:
                log.exception("could not look after the room on the disk")
            self.look_at_room.wait(disk_room.CHECK_SEC)
            self.look_at_room.clear()

    def check_room(self):
        """Below the stop line the running meeting's sound stops being recorded, for
        the rest of the meeting. Captions and the text go on."""
        low = disk_room.low()
        deleted = self._drop_erased()
        part, stopped, again = None, False, []
        with self.lock:
            changed, self.room_low = low != self.room_low, low
            if low and self.state != "idle" and self.cur_record and not self.room_stop:
                mid = self.meeting_id
                self.room_stop = {"at": db.now()}
                part = self.halted[mid] = {
                    "snap": self.recorder.halt(), "path": None, "done": threading.Event(), "ended": False,
                    "ctx": {"live_since": self.live_since, "started": self.meeting_started, "copy_partial": True}}
                stopped = True
                self.stops_to_note[mid] = self.room_stop["at"]
                log.warning("meeting %s: little space left, the recording stops here", mid)
            # Held because there was no room for them; now there may be.
            for held_mid, held in list(self.halted.items()):
                if held["done"].is_set() and held["snap"] is not None and self._may_try(held) \
                        and (held_mid == self.meeting_id or held["ended"]) \
                        and held_mid not in deleted and not self.quit_writes_held:
                    held["done"].clear()
                    again.append((held_mid, held))
        for held_mid, held in ([(mid, part)] if part else []) + again:
            threading.Thread(target=self._write_part, args=(held_mid, held), daemon=True, name="recording-part").start()
        if stopped:
            self.tell_shell()
        if stopped and self.sound_trouble:  # a meeting with no window on screen: it comes, to say so
            self.sound_trouble(mid, "no-room")
        if changed or stopped:
            self._pub_state()
        self._note_stops()
        self._list_unlisted()

    def _part_fits(self, part):
        """Whether the first part of a recording can be written and still leave the text some room."""
        left = disk_room.free()
        return left is None or left - max(map(len, part["snap"])) * 2 >= self.PART_LEAVES

    def _write_failed(self, part):
        part["failed"] = (time.monotonic(), disk_room.free() or 0)

    def _may_try(self, part):
        failed = part.get("failed")
        if failed and time.monotonic() - failed[0] < self.RETRY_SEC \
                and (disk_room.free() or 0) <= failed[1] + self.RETRY_ROOM:
            return False
        return self._part_fits(part)

    def _drop_erased(self):
        """A meeting erased for good takes its held sound with it. Returns those in
        Recently deleted: held, and nothing written for them unless restored."""
        deleted = set()
        for mid, part in list(self.halted.items()):
            if not part["ended"] or not part["done"].is_set():
                continue
            try:
                if db.query_one("SELECT 1 x FROM meetings WHERE id=?", (mid,)):
                    self.held_deleted.discard(mid)  # restored
                    continue
                if any(number == mid for number, _ in trash.deleted_meetings()):
                    deleted.add(mid)
                    self.held_deleted.add(mid)
                    continue
            except Exception as error:
                log.warning("could not look up a held recording's meeting: %s", describe(error))
                deleted.add(mid)  # not written while that cannot be told
                continue
            self.halted.pop(mid, None)
            self.recorder.ended.pop(mid, None)
            self.recordings_lost.pop(mid, None)
            self.recording_lost.discard(mid)
        return deleted

    def _write_held(self):
        """Before quitting: one more try for what is held, there may be room by now.
        A try under way is waited for."""
        self.quit_writes_held = True  # from here on only this thread starts one
        for mid, part in list(self.halted.items()):
            while True:
                part["done"].wait()
                with self.lock:
                    if part["done"].is_set():
                        part["done"].clear()
                        break
            if part["snap"] is None:
                part["done"].set()
            elif self.unfinished() or self._part_fits(part):
                self._write_part(mid, part)  # with lines still waiting, the text keeps its room
            else:
                self._write_into_last_room(mid, part)

    def _write_into_last_room(self, mid, part):
        """At quit, with every line written: the recording may have the room kept for
        the text, all but what the database needs to be opened again."""
        if not disk_room.hold_back():
            part["done"].set()
            return
        try:
            self._write_part(mid, part, last_room=True)
        finally:
            disk_room.give_back()

    def _write_part(self, mid, part, last_room=False):
        """A held recording, written and listed now that it fits. One that does not,
        or fails, stays held."""
        try:
            if max(map(len, part["snap"])) < SAMPLE_RATE:  # nothing that would be a recording
                self.recorder.listed(mid)
                part["snap"] = None
                return
            if not last_room and not self._part_fits(part):
                log.warning("meeting %s: no room to write the recording yet", mid)
                return
            if part["ended"] and not db.query_one("SELECT 1 x FROM meetings WHERE id=?", (mid,)):
                return  # deleted: nothing is written for it, unless it is restored
            self.recordings_lost.pop(mid, None)  # set again if this try fails too
            path = self._write_recording(mid, part["snap"], part["ctx"])
            if mid in self.recordings_lost:
                self._write_failed(part)
            if mid not in self.recordings_lost:
                part["snap"], part["path"] = None, path
                if part["ended"]:
                    self._saved_after_all(mid, part)
                else:
                    self._pub_state()  # the window may now say that it is saved
            elif not part["ended"]:  # said only if it fails at the end too
                del self.recordings_lost[mid]
                self.recording_lost.discard(mid)
        except Exception:
            self._write_failed(part)
            log.exception("could not write the held recording of meeting %s", mid)
        finally:
            part["done"].set()

    def _saved_after_all(self, mid, part):
        """A recording said to be unsaved has been written since: that is taken back."""
        self.recording_lost.discard(mid)
        self.recording_notices.pop(mid, None)
        self._forget_ours(mid)
        self.halted.pop(mid, None)
        if self.recording_written_late:
            try:  # what was noted of it as unwritten is no longer so
                self.recording_written_late(mid)
            except Exception:
                log.exception("could not tell that meeting %s's recording was written", mid)
        log.info("meeting %s: recording written now that there is room", mid)
        bus.publish({"type": "meeting_updated", "meeting_id": mid}, store=False)
        self._pub_state()

    def _finish_recording(self, mid, snap, ctx):
        """The recording of an ended meeting. Returns the meeting's audio path. One
        that there is no room for is held, to be written when there is."""
        part = self.halted.get(mid)
        halted = part is not None
        if halted:
            part["done"].wait()
        elif ctx.get("never_recorded"):
            self.recording_lost.add(mid)  # also where not a line shows there was a meeting to record
            return None  # asked for and not made: said like any recording that is not there
        else:
            done = threading.Event()
            done.set()
            part = {"snap": snap, "ctx": ctx, "path": None, "done": done}
        if part["snap"] is not None:
            # The text keeps its room here too: its last lines are not all written yet.
            if max(map(len, part["snap"])) < SAMPLE_RATE or self._part_fits(part):
                part["path"] = self._write_recording(mid, part["snap"], part["ctx"])
                if mid not in self.recordings_lost or not (halted or disk_room.low()):
                    part["snap"] = None  # written, or failed for something other than room
                else:
                    self._write_failed(part)
            else:
                log.warning("meeting %s: no room to write the recording yet", mid)
                self.recordings_lost[mid] = bool(part["ctx"].get("copy_partial"))
                self.recording_lost.add(mid)  # said as unsaved for as long as it is
        if part["snap"] is None:
            self.halted.pop(mid, None)
        else:
            part["ended"] = True  # for as long as Deban runs; a running copy outlasts that
            self.halted[mid] = part
        return part["path"]

    def _note_stops(self):
        """Kept with the meeting, so that History can say what there is of its recording."""
        for mid, at in list(self.stops_to_note.items()):
            try:
                db.update("meetings", mid, {"recording_stopped_at": at})
            except Exception as error:
                log.warning("when a recording stopped is not noted yet: %s", describe(error))
                return
            del self.stops_to_note[mid]

    def _room_stop_now(self):
        """What the window is told of the running meeting's stop. "saved" only once
        what was recorded before it is written and listed."""
        stop = self.room_stop
        if not stop or not stop["at"]:
            return stop
        mid = self.meeting_id
        part = self.halted.get(mid)
        saved = bool(part and part["snap"] is None and part["path"]
                     and not any(entry["meeting_id"] == mid for entry in list(self.unlisted)))
        return {**stop, "saved": saved}

    def _list_unlisted(self):
        """Lists the recordings that were written while the database could not take them."""
        while self.unlisted:
            entry = self.unlisted[0]
            mid, path = entry["meeting_id"], entry["path"]
            try:
                meeting = db.query_one("SELECT audio_path FROM meetings WHERE id=?", (mid,))
                if meeting:
                    if not db.query_one("SELECT 1 x FROM audio_segments WHERE meeting_id=? AND path=?", (mid, path)):
                        db.insert("audio_segments", entry)
                    if not meeting["audio_path"]:
                        db.execute("UPDATE meetings SET audio_path=? WHERE id=?", (path, mid))
            except Exception as error:
                log.warning("a recording is still not listed: %s", describe(error))
                return
            self.unlisted.popleft()
            if meeting:  # one in Recently deleted keeps its note, for a later start
                self.recorder.listed(mid)
                self._pub_state()

    def text_of_unsaved(self):
        """Every caption of the running meeting and of those with lines still waiting,
        in the order spoken, waiting lines included: what there is to copy when
        nothing can be written."""
        waiting = [line["row"] for line in list(self.unsaved)]  # before the database, so none is missed
        mids = {row["meeting_id"] for row in waiting}
        if self.meeting_id:
            mids.add(self.meeting_id)
        parts, total = [], 0
        for mid in sorted(mids):
            rows = db.query("SELECT meeting_id, speaker_id, unsure, ts, text, corrected_text FROM utterances "
                            "WHERE meeting_id=? ORDER BY ts, id", (mid,))
            written = {(r["ts"], r["speaker_id"], r["text"]) for r in rows}
            rows += [r for r in waiting if r["meeting_id"] == mid and (r["ts"], r["speaker_id"], r["text"]) not in written]
            lines = [f"[{datetime.datetime.fromtimestamp(r['ts']):%H:%M:%S}] {self._name_of(self._spk_of(r), mid)}: "
                     f"{r.get('corrected_text') or r['text']}" for r in sorted(rows, key=lambda r: r["ts"])]
            total += len(lines)
            if lines:
                parts.append("\n".join(lines))
        return {"text": "\n\n".join(parts), "lines": total}

    def _name_of(self, spk, mid):
        if spk == UNSURE:
            return config.unsure_label()
        if spk == SELF:
            return config.own_label()
        number = self.labels_of.get(mid, {}).get(spk)
        if number is not None and not self.speakers.is_named(spk):
            return config.anon_label(number)  # as on screen, whether or not it could be written
        return self.disp(spk, mid)

    # Who paused. A pause made in the window is ended only there; a connected app
    # ends only one it made itself. The window's press on a pause already there
    # makes it the window's.
    paused_by_app = False
    pause_spans = ()   # of the running meeting, as kept in its row
    title_lang = None  # what the running meeting is called in until it has a name

    def _keep_pauses(self, mid):
        try:  # a full disk or a failing database never stops a pause or an end
            db.update("meetings", mid, {"pauses": json.dumps(self.pause_spans)})
        except Exception as error:
            log.warning("meeting %s: its pauses could not be noted: %s", mid, describe(error))

    def _end_pause(self):
        """Puts down when the pause there is came to its end."""
        if self.pause_spans and self.pause_spans[-1]["to"] is None:
            self.pause_spans[-1]["to"] = round(time.time(), 3)

    def pauses_of(self, mid, row) -> list:
        """When a meeting was paused, oldest first; [] for one of an earlier version."""
        with self.lock:
            if mid == self.meeting_id:
                return [dict(span) for span in self.pause_spans]
        try:
            kept = json.loads(row.get("pauses") or "[]")
        except ValueError:
            return []
        return kept if isinstance(kept, list) else []

    def pause(self, by_app=False):
        with self.lock:
            if not by_app:
                self.paused_by_app = False
            if self.state != "recording":
                return
            for vad in self.vads.values():
                vad.flush()
            if self.native_capture_hold:
                self.native_capture_hold(self.meeting_id, True)
            self.state = "paused"
            self.paused_by_app = by_app
            self._pause_started = time.time()
            at = max(0.0, self._pause_started - (self.meeting_started or self._pause_started))
            self.pause_spans = [*self.pause_spans,  # "at" is on the time line of the captions
                                {"at": round(at, 2), "from": round(self._pause_started, 3), "to": None}]
            self._keep_pauses(self.meeting_id)
            self.sound.pause()
            self._pause_mark(True)
            levels_log.info("meeting %s paused", self.meeting_id)
        self.tell_shell()
        self._pub_state()

    def resume(self, by_app=False):
        with self.lock:
            if self.state != "paused" or (by_app and not self.paused_by_app):
                return False
            gap = time.time() - (self._pause_started or time.time())
            if self.meeting_started:
                self.meeting_started += gap
                self._pauses.append((time.time(), gap))
            if self.live_since:
                self.live_since += gap
            self._pause_started = None
            self._end_pause()
            self._keep_pauses(self.meeting_id)
            self.last_activity = time.time()
            self.mic_since = time.monotonic()
            self.state = "recording"
            self.sound.resume()
            self._pause_mark(False)
            if self.native_capture_hold:
                self.native_capture_hold(self.meeting_id, False)
            self.capture_seen = None if self.capture_seen is None else time.monotonic()  # nothing was sent meanwhile
            levels_log.info("meeting %s resumed", self.meeting_id)
            if self.cur_record:
                self._native_record_offset = max(self._native_record_samples.values())
                self._native_record_anchor = time.monotonic()
        self.tell_shell()
        self._pub_state()
        return True

    def end_meeting(self, expected_mid=None, by_user=False, cut_off=None):
        with self.lock:
            if self.state == "idle" or not self.meeting_id:
                return None
            mid = self.meeting_id
            if expected_mid is not None and mid != expected_mid:
                return None
            for vad in self.vads.values():
                vad.flush()
            line = self.sound.line(self.cur_mic, last=True)
            if line:
                levels_log.info(line)
            self.sound.pause()
            self._pause_mark(False)
            if self.pause_spans:  # ended while paused: the pause ends with the meeting
                self._end_pause()
                self._keep_pauses(mid)
            transcription_done = threading.Event()
            self.transcribe_q.put((None, None, None, transcription_done))
            snap = self.recorder.stop_snapshot()
            self.written[mid] = threading.Event()  # before it stops being the live one
            self.recognised[mid] = threading.Event()
            self.state = "idle"
            self.meeting_id = None
            buf, self.topic_buffer = self.topic_buffer, []
            ctx = {"copy_partial": self.cur_record and self.recorder.unprotected,
                   "pauses": list(self._pauses),
                   "live_since": self.live_since, "started": self.meeting_started,
                   "brief": self.cur_brief, "last_topic": self.last_topic, "title_lang": self.title_lang,
                   "roster": set(self.roster), "cap": self.cur_max_spk,
                   "by_user": by_user, "cut_off": cut_off, "ended": db.now(),
                   "never_recorded": bool(self.room_stop) and self.room_stop["at"] is None}
            self.room_stop = None
            self.labels_of[mid] = dict(self.anon_seq)
            self.ended_ctx[mid] = ctx
            self.archiving_ids.add(mid)
            self._pause_started = None
            self.meeting_terms = []
            self.meeting_rules = []
            self.cur_brief = ""
            self.live_embs = {}
            self.asr.set_glossary(glossary.load())
        self.tell_shell()
        if self.native_capture_stop:
            self.native_capture_stop(mid)
        self._pub_state()
        bus.clear_history()
        bus.publish({"type": "reset"}, store=False)
        bus.publish({"type": "notice", "text": "archiving"}, store=False)
        threading.Thread(target=self._archive, args=(mid, buf, snap, ctx, transcription_done), daemon=True).start()
        return mid

    # How long the summary of an ended meeting waits for lines still to be written.
    SAVE_BEFORE_SUMMARY_SEC = 30.0
    # When the app vanished without saying anything, so that nobody chose to wait
    # and nobody can be asked: how long without anything getting written.
    STALL_SEC = 600.0
    # And how long at most, from when it vanished, this process stays for anything
    # not written. With the app there, the person decides how long.
    KEEP_FOR_SEC = 30 * 60.0

    def app_vanished(self):
        """The app is gone without a word."""
        if self.vanished_at is None:
            self.vanished_at = time.monotonic()
        self.unattended = True

    def _time_left(self):
        """Of the time this process stays with nobody to ask; counted from the first
        look where the vanishing itself was not noted."""
        if self.vanished_at is None:
            self.vanished_at = time.monotonic()
        return self.vanished_at + self.KEEP_FOR_SEC - time.monotonic()

    def hurry(self):
        """Quit now: what is not written yet is given up. The person was told."""
        self.hurried.set()

    def _wait_until_written(self, mids):
        """For as long as it takes, unless told to stop."""
        left, since = None, time.monotonic()
        told = False
        while not self.hurried.is_set():
            now_left = self.unfinished()
            if not now_left and all(self.recognised[m].is_set() for m in mids if m in self.recognised):
                return
            if now_left and not told and self.on_waiting:
                told = True
                self.on_waiting(now_left)
            if now_left != left:
                left, since = now_left, time.monotonic()
                self._pub_state()
            elif self.unattended and (time.monotonic() - since > self.STALL_SEC or self._time_left() <= 0):
                log.warning("quitting with %d stretches of speech not written", now_left)
                return
            time.sleep(0.2)  # not a wait on the event: a signal handler sets it
        log.warning("quit without waiting: %d stretches of speech not written", self.unfinished())

    def shutdown(self):
        """Before the process exits. Ends the meeting and returns once every ended
        meeting's recording and lines are on disk, or the person has chosen not to
        wait for the lines. No AI answer is waited for: a meeting not finished here
        is summarized at the next start."""
        with self._quit_lock:
            if self.quitting:
                return
            self.quitting = True
            self.end_meeting(by_user=True)
            self._pub_state()
            pending = [(mid, self.ended_ctx.get(mid)) for mid in list(self.archiving_ids)]
            for mid, _ in pending:
                if mid in self.written:
                    self.written[mid].wait()  # the app may stop waiting; this process does not
            self._wait_until_written([mid for mid, _ in pending])
            for mid, ctx in pending:
                try:
                    if mid not in self.written:
                        # A summary being recovered at this start: recover it again next time.
                        db.execute("UPDATE meetings SET status='live' WHERE id=?", (mid,))
                        continue
                    if ctx:
                        # Or the next start would call it a meeting that did not end normally.
                        self._name_unnamed(mid, ctx["started"], lang=ctx.get("title_lang"))
                except Exception:
                    log.exception("could not finish saving meeting %s before quitting", mid)
            self._write_held()

    def _write_recording(self, mid, snap, ctx):
        """The recording's file, then its rows. A database that cannot be read or
        written costs a row at most, never the file. Returns the meeting's audio path."""
        earlier, part = None, 0
        try:
            earlier = (db.query_one("SELECT audio_path FROM meetings WHERE id=?", (mid,)) or {}).get("audio_path")
            part = db.query_one("SELECT COUNT(*) c FROM audio_segments WHERE meeting_id=?", (mid,))["c"]
            if earlier and part == 0:
                db.insert("audio_segments", {"meeting_id": mid, "path": earlier, "start_off": 0, "duration": None})
                part = 1
        except Exception:
            log.exception("could not look up earlier recordings of meeting %s", mid)
        start_off = max(0.0, (ctx["live_since"] or ctx["started"]) - ctx["started"])
        note = self._note_recording(mid, snap, start_off)
        try:
            seg = self.recorder.save_segment(mid, snap, part=part)
        except Exception:
            log.exception("could not write the recording of meeting %s", mid)
            if note:  # there is no file for it to name
                self.recorder.listed(mid)
            if mid not in self.halted:  # a held one would be tried again at once
                self.look_at_room.set()
            self.recordings_lost[mid] = bool(ctx.get("copy_partial"))
            if not earlier:
                self.recording_lost.add(mid)
            return earlier
        if not seg:
            self.recording_short.add(mid)
            return earlier
        path, dur = seg
        disk_room.give_back()  # the file is written: the database has its room to list it
        entry = {"meeting_id": mid, "path": path, "start_off": start_off, "duration": dur}
        try:
            db.insert("audio_segments", entry)
            self.recorder.listed(mid)
        except Exception:
            log.exception("recording of meeting %s written but not listed", mid)
            self.unlisted.append(entry)  # tried again; its note serves a later start
        if not earlier:
            try:
                db.execute("UPDATE meetings SET audio_path=? WHERE id=?", (path, mid))
            except Exception:
                log.exception("recording of meeting %s written but not set", mid)
        return earlier or path

    def _note_recording(self, mid, snap, start_off):
        """A recording without a running copy gets a note of its name first: written
        but not listed, a later start finds it. Returns whether one was made here."""
        if mid in self.recorder.ended or max(len(snap[0]), len(snap[1])) < SAMPLE_RATE:
            return False
        try:
            uuid = db.query_one("SELECT uuid FROM meetings WHERE id=?", (mid,))["uuid"]
        except Exception:
            log.exception("could not note the recording of meeting %s", mid)
            return False
        left = partial_audio.note(mid, uuid, start_off)
        if left:
            self.recorder.ended[mid] = left
        return bool(left)

    def _end_warning(self, mid, ctx, cut_off):
        """What the window says instead of "saved". A recording that could not be
        written comes first, and the text is only promised when all of it is there."""
        if mid not in self.recordings_lost:
            return cut_off
        try:
            kept = mid not in self.lines_dropped and not self._unsaved_of(mid) and db.query_one("SELECT 1 x FROM utterances WHERE meeting_id=? LIMIT 1", (mid,))
        except Exception:
            kept = False
        return "not_recorded" if kept else "not_recorded_no_text"

    def _say_unsaved(self, mid, ctx, cut_off):
        """The meeting may have ended with no window on screen, so the warning is kept,
        in memory and on disk, until the person closes it."""
        warning = self._end_warning(mid, ctx, cut_off)
        if mid in self.recordings_lost:
            self.unsaved_recording = {"meeting_id": mid, "warning": warning, "partial": self.recordings_lost[mid]}
            partial_audio.note_unsaved(self.unsaved_recording)
            self._pub_state()
        return warning

    def _archive(self, mid, buf, snap, ctx, transcription_done):
        self.llm.set_meeting_ctx(mid)
        warning = None  # why it ended on its own, said instead of "saved"
        told = False  # whether the window has been told about the recording
        try:
            # The recording first: it is held only in memory, and what follows can
            # take minutes, fail, or be cut short by quitting.
            audio_path = self._finish_recording(mid, snap, ctx)
            self.written[mid].set()
            # Written now: none of the time still to come is part of the meeting.
            duration = ctx["ended"] - (ctx["live_since"] or ctx["started"])
            try:
                duration += (db.query_one("SELECT duration FROM meetings WHERE id=?", (mid,)) or {}).get("duration") or 0
                db.execute("UPDATE meetings SET ended_at=?, duration=? WHERE id=?", (ctx["ended"], duration, mid))
            except Exception:
                log.exception("could not note the end of meeting %s", mid)
            transcription_done.wait()
            self.recognised[mid].set()
            # The summary is made from the lines, so give the last ones time to be written.
            # While quitting waits for them, so does this.
            deadline = time.monotonic() + self.SAVE_BEFORE_SUMMARY_SEC
            while self._unsaved_of(mid) and (self.quitting or time.monotonic() < deadline) \
                    and not self.hurried.is_set():
                time.sleep(0.2)
            if self.hurried.is_set():
                return  # left unfinished: the next start finishes it from what is written
            # Now, not after the summary, which can take minutes.
            told = True
            if self._note_lost_recording(mid):
                self._pub_state()
            lines_missing = self._unsaved_of(mid)
            heard = self._unsaved_of(mid) or \
                db.query_one("SELECT 1 x FROM utterances WHERE meeting_id=? LIMIT 1", (mid,))
            warning = ctx["cut_off"] if heard or ctx["cut_off"] == "stalled" else "no_speech"
            if self.llm.available and buf:
                try:
                    self._summarize(mid, buf, brief=ctx["brief"], last_topic=ctx["last_topic"])
                except Exception:
                    log.exception("final segment summarize failed")
            named = {}  # the title the AI gives along with the summary
            summary, todos, decisions, summary_error = self._summary_or_reason(mid, ctx["brief"], named)
            if lines_missing and not summary_error and self.llm.available:
                summary_error = "lines_unsaved"  # can be made again once they are written
            prev = db.query_one("SELECT summary, todos, decisions FROM meetings WHERE id=?", (mid,)) or {}
            summary = summary or json.loads(prev.get("summary") or "[]")
            todos = todos or json.loads(prev.get("todos") or "[]")
            decisions = decisions or json.loads(prev.get("decisions") or "[]")
            try:
                from . import memory as _mem
                from .context import profile as _prof
                _mem.extract_from_meeting(mid, self.llm, self.src_lang_name(mid), todos=todos,
                                          self_names=[config.get("self_name") or "", _prof.load().get("name") or "", *(config.get("my_names") or [])])
            except Exception:
                log.exception("memory extraction failed")
            try:
                self._refine_topics(mid)
            except Exception:
                log.exception("topic refine failed (keeping live topics)")
            title = self._name_meeting(mid, ctx, named.get("title"))
            db.update("meetings", mid, {
                "status": "done", "ended_at": ctx["ended"], "duration": duration,
                # None never goes over a path: a held recording may have been written since.
                **({"audio_path": audio_path} if audio_path else {}),
                "language": config.get("src_lang"), "summary": db.to_json(summary),
                "todos": db.to_json(todos), "decisions": db.to_json(decisions), "summary_error": summary_error})
            with self.lock:
                idle_now = self.state == "idle"
            if idle_now and not self.unsaved:  # a waiting line may be an unnamed speaker's
                self.speakers.purge_unnamed()
            warning = self._say_unsaved(mid, ctx, warning)
            bus.publish({"type": "meeting_done", "meeting_id": mid, "title": title,
                         "warning": warning, "summary_failed": bool(summary_error),
                         "unsaved": self._unsaved_of(mid)}, store=False)
            log.info("meeting %s archived", mid)
            self._translate_summary_later(mid)
        except Exception:
            log.exception("archive failed for meeting %s", mid)
            try:
                db.execute("""UPDATE meetings SET status='done', ended_at=COALESCE(ended_at, ?)
                              WHERE id=? AND status='live'""", (db.now(), mid))
            except Exception:  # a full disk, or the next start finishes it: the window is still told
                log.exception("could not note the end of meeting %s", mid)
            transcription_done.wait()
            bus.publish({"type": "meeting_done", "meeting_id": mid, "title": "", "failed": True,
                         "warning": self._say_unsaved(mid, ctx, warning), "unsaved": self._unsaved_of(mid)},
                        store=False)
        finally:
            self.llm.set_meeting_ctx(None)
            self.archiving_ids.discard(mid)
            self.ended_ctx.pop(mid, None)
            self.written[mid].set()  # also when it failed: there is nothing left to wait for
            self.recognised[mid].set()
            if not told:
                self._note_lost_recording(mid)
            self._pub_state()

    def recording_of(self, mid):
        """What can be said of a meeting's recording: "saved", "lost" (one was asked
        for and was never written), "copy" (not written yet, and its running copy
        is still there), "copy_part" (the same, and the copy holds only the first
        part), or "" when none is certain."""
        written = self.written.get(mid)
        if mid == self.meeting_id or (written and not written.is_set()):
            return ""  # not due yet
        if mid in self.recording_lost:  # seen to fail, whatever the database can tell
            state = "lost"
        else:
            state = meetings.recording_state(mid)
            if state == "lost" and mid in self.recording_short:
                state = ""
        # Not "lost" while its sound is still in the running copy: a later start tries again.
        copy = self.copy_of(mid) if state == "lost" else ""
        return {"all": "copy", "part": "copy_part"}.get(copy, state)

    def copy_of(self, mid):
        """The running copy left of a meeting's sound: "all" of it, only the first
        "part", or "" for none that a recording could be made from."""
        copies = partial_audio.with_sound()
        if mid not in copies:
            return ""
        return "part" if copies[mid] or self.recordings_lost.get(mid) else "all"

    def recording_result(self, mid, row=None) -> dict:
        """What there is of a meeting's recording, for History and for a connected
        app alike. "saved": "full"; "part", only what came before it stopped; "none",
        asked for and not there; or None while that is not settled, and where no
        recording was asked for. "stopped_at": when it stopped, or how far what is
        saved goes, or None. "from_copy": the part was made from the running copy."""
        row = row or db.query_one("SELECT * FROM meetings WHERE id=?", (mid,))
        if not row:
            return {"saved": None, "stopped_at": None}
        with self.lock:
            running = mid == self.meeting_id and self.state != "idle"
            stop = dict(self.room_stop) if running and self.room_stop else None
        part = self.halted.get(mid)
        unlisted = any(entry["meeting_id"] == mid for entry in list(self.unlisted))
        reached = row.get("recording_saved_to")  # made from the copy: less than until the stop
        stopped = reached or row.get("recording_stopped_at") or self.stops_to_note.get(mid)
        if running:
            saved = None
            if stop and stop["at"] is None:  # not recorded at all
                saved, stopped = "none", None
            elif stop:
                stopped = stop["at"]
                if part and part["snap"] is None:  # what came before the stop is dealt with
                    saved = None if part["path"] and unlisted else "part" if part["path"] else "none"
            return {"saved": saved, "stopped_at": stopped}
        written = self.written.get(mid)
        if written and not written.is_set():
            return {"saved": None, "stopped_at": stopped}  # being written
        listed = bool(row.get("audio_path")) or unlisted \
            or bool(db.query_one("SELECT 1 x FROM audio_segments WHERE meeting_id=?", (mid,)))
        # What was noted for a connected app when the meeting ended, which outlasts a quit.
        from . import connector_store
        noted = (connector_store.verdict_of(row) or {}).get("recording")
        if listed:
            saved = "part" if stopped or noted == "partial" else "full"
        elif mid in self.recordings_lost or noted or self.recording_of(mid) in ("lost", "copy", "copy_part"):
            saved = "none"
        else:
            saved = None
        return {"saved": saved, "stopped_at": stopped, "from_copy": saved == "part" and bool(reached)}

    def recording_held(self, mid) -> bool:
        """The recording of an ended meeting is still only in memory: it can be saved
        once there is room, and quitting before then may lose it."""
        part = self.halted.get(mid)
        return bool(part and part["ended"] and part["snap"] is not None and mid not in self.held_deleted)

    def _lost_notices(self):
        return [{**notice, "held": True} if self.recording_held(mid) else notice
                for mid, notice in list(self.recording_notices.items())]

    def recordings_waiting(self) -> int:
        """Recordings of ended meetings that are still only in memory, which quitting
        may lose. Told from memory alone: asked when the database may be failing."""
        return sum(1 for mid, part in list(self.halted.items())
                   if part["ended"] and part["snap"] is not None and mid not in self.held_deleted)

    def only_in_memory(self) -> bool:
        """A recording, or lines, that would be lost with this process: held for lack of
        room, of a running meeting with no copy on disk, or lines the database has not
        taken. Told from memory alone."""
        held = any(part["snap"] is not None and mid not in self.held_deleted
                   for mid, part in list(self.halted.items()))
        unprotected = self.state != "idle" and self.cur_record and self.recorder.unprotected
        return bool(held or unprotected or self.unsaved)

    # A process that stays for what is only in memory tries to write it this often.
    KEEP_SECONDS = 30.0

    def keep_until_written(self):
        """After a quit nobody asked for (the app is gone without a word): while a
        recording or lines are only in memory this process stays, and writes them
        once it can, for KEEP_FOR_SEC at most: it holds that memory and the data,
        which a disk that stays full must not keep for good. The person's "now"
        ends the wait, and so does ending this process, as a shutdown does."""
        next_try = None
        while not self.hurried.is_set() and self.only_in_memory():
            left = self._time_left()
            if left <= 0:
                self._give_up_on_memory()
                return
            if next_try is None:
                log.warning("not quitting: something is only in memory, and is written once there is room, "
                            "for %.0f more minutes at most", left / 60)
                next_try = time.monotonic() + self.KEEP_SECONDS
            elif time.monotonic() >= next_try:
                self._write_held()
                next_try = time.monotonic() + self.KEEP_SECONDS
            time.sleep(min(0.2, left))  # lines are written by their own thread meanwhile

    def _give_up_on_memory(self):
        """The time is up. The text, being small, is tried once more on its own, with
        whatever room was held for the database. What still is not written is lost,
        and the log says what kind of thing and how much of it, nothing of what."""
        disk_room.give_back()
        self._save_again()
        sound = sum(max(map(len, part["snap"])) for mid, part in list(self.halted.items())
                    if part["snap"] is not None and mid not in self.held_deleted) / SAMPLE_RATE
        lines = [line["row"]["ts"] for line in list(self.unsaved)]
        if sound or lines:
            log.warning("quitting with the time up; not written: recording of %.0f s, %d lines of text over %.0f s",
                        sound, len(lines), max(lines) - min(lines) if lines else 0)
        else:
            log.info("quitting with the time up; everything was written at the last try")

    def text_kept(self, mid):
        """Whether "the text is still there" can be said: every line was seen to be
        written. Only the run that ended the meeting can have seen that: lines that
        were waiting when a process ended are gone without a trace."""
        recognised = self.recognised.get(mid)
        if not recognised or not recognised.is_set() or self.hurried.is_set() \
                or mid in self.lines_dropped or self._unsaved_of(mid):
            return False
        return bool(db.query_one("SELECT 1 x FROM utterances WHERE meeting_id=? LIMIT 1", (mid,)))

    def _note_lost_recording(self, mid):
        """Has the window say that this meeting's recording is not there, if so.
        Returns whether it does."""
        notice = {"id": mid, "at": 0, "title": "", "text": False}
        try:
            if self.recording_of(mid) != "lost":
                return False
            m = db.query_one("SELECT title, started_at FROM meetings WHERE id=?", (mid,))
            if not m:
                return False
            if self._notice_key(mid, m["started_at"]) in config.get("recording_lost_seen"):
                self._forget_ours(mid)
                return False  # closed already; History goes on saying it
            title = m["title"] or self._fallback_title(datetime.datetime.fromtimestamp(m["started_at"]))
            notice.update(at=m["started_at"], title=title, text=self.text_kept(mid))
        except Exception as e:  # said without them when the failure was seen here
            log.warning("recording of meeting %s: not all could be looked up: %s", mid, describe(e))
            if mid not in self.recording_lost:
                return False
        self.recording_notices[mid] = notice
        return True

    def _forget_ours(self, mid):
        """The notice about this meeting has been closed: ours about it goes too."""
        if self.unsaved_recording and self.unsaved_recording["meeting_id"] == mid:
            self.unsaved_recording = None
            partial_audio.note_unsaved(None)

    @staticmethod
    def _notice_key(mid, started_at):
        return f"{mid}:{int(started_at)}"  # the time too: another database counts from 1 again

    def recording_notice_seen(self, mid):
        """The window closed the notice: not to be shown at a later start."""
        notice = self.recording_notices.pop(mid, None)
        if not notice:
            return
        self._forget_ours(mid)
        seen = [*config.get("recording_lost_seen"), self._notice_key(mid, notice["at"])]
        try:
            config.update({"recording_lost_seen": seen[-50:]})
        except OSError as e:  # closed for this run, and shown again at the next start
            log.warning("that a notice was closed could not be saved: %s", describe(e))
        self._pub_state()

    def _note_recordings_lost_before(self, orphans):
        """At a start, for meetings nobody may have been told about: those that were
        cut off, and the last one, which quitting may have ended."""
        last = db.query_one("SELECT id FROM meetings ORDER BY started_at DESC LIMIT 1")
        for mid in sorted({*orphans, *([last["id"]] if last else [])}):
            self._note_lost_recording(mid)

    def forget_recording_notice(self, mid):
        """The meeting was deleted: nothing about its recording is to stay on screen."""
        told = self.recording_notices.pop(mid, None)
        ours = self.unsaved_recording and self.unsaved_recording["meeting_id"] == mid
        self._forget_ours(mid)
        if told or ours or mid in self.unrecovered_ids:
            self._pub_state()

    def bind_speaker(self, src_id: int, dst_id: int):
        if dst_id not in self.bind_backup:
            self.bind_backup[dst_id] = self.speakers.snapshot(dst_id)
        self.speakers.merge(src_id, dst_id)
        db.execute("DELETE FROM meeting_anon_labels WHERE speaker_id=?", (src_id,))
        if src_id in self.roster:
            self.roster.discard(src_id)
            self.roster.add(dst_id)
        bus.publish({"type": "speaker_merge", "from": src_id, "to": dst_id,
                     "name": self.disp(dst_id)})
        bus.publish({"type": "roster"}, store=False)

    def _recalc_cap(self, mid):
        named = db.query_one("SELECT COUNT(*) c FROM meeting_participants WHERE meeting_id=?", (mid,))["c"]
        total = named + self.cur_unknown
        self.cur_max_spk = total if total > 0 else 0
        db.execute("UPDATE meetings SET max_spk=? WHERE id=?", (self.cur_max_spk, mid))
        return False

    def roster_edit(self, mid, action, sid=None):
        with self.lock:
            if self.meeting_id != mid or self.state == "idle":
                return False
            added_voiced = False
            if action == "add" and sid:
                if not db.query_one("SELECT 1 x FROM meeting_participants WHERE meeting_id=? AND speaker_id=?",
                                    (mid, sid)):
                    c = db.query_one(
                        "SELECT name, embedding IS NOT NULL AND embedding != '' AS v FROM speakers WHERE id=?",
                        (sid,))
                    db.insert("meeting_participants", {"meeting_id": mid, "speaker_id": sid,
                                                       "name": (c or {}).get("name", "")})
                    if c and c["v"]:
                        self.roster.add(sid)
                        added_voiced = True
            elif action == "remove" and sid:
                db.execute("DELETE FROM meeting_participants WHERE meeting_id=? AND speaker_id=?", (mid, sid))
                self.roster.discard(sid)
                if not self.speakers.is_named(sid):
                    n = db.query_one("SELECT COUNT(*) c FROM utterances WHERE meeting_id=? AND speaker_id=?",
                                     (mid, sid))["c"]
                    if n == 0:
                        self.speakers.remove(sid)
                        db.execute("DELETE FROM meeting_anon_labels WHERE meeting_id=? AND speaker_id=?", (mid, sid))
            elif action == "add_unknown":
                self.cur_unknown = min(20, self.cur_unknown + 1)
            elif action == "remove_unknown":
                self.cur_unknown = max(0, self.cur_unknown - 1)
            else:
                return False
            lock_changed = self._recalc_cap(mid)
        if lock_changed:
            self._pub_state()
        if action == "add" and sid and added_voiced:
            self._retro_match(mid, sid)
        bus.publish({"type": "roster"}, store=False)
        return True

    def _retro_match(self, mid, sid):
        thr = float(config.get("spk_threshold"))
        moved = 0
        for u in db.query("SELECT id, speaker_id FROM utterances WHERE meeting_id=?", (mid,)):
            old = u["speaker_id"]
            if old == sid or old < 0 or self.speakers.is_named(old):
                continue
            rec = self.live_embs.get(u["id"])
            if not rec:
                continue
            emb, dur = rec
            c = self.speakers.centroid_of(sid)
            if c is None or float(emb @ c) < thr:
                continue
            db.execute("UPDATE utterances SET speaker_id=? WHERE id=?", (sid, u["id"]))
            self.reassign_feedback(u["id"], old, sid)
            bus.publish({"type": "utterance_speaker", "uid": u["id"], "spk": sid,
                         "name": self.disp(sid), "named": True})
            moved += 1
        if moved:
            log.info("retro-matched %d utterances to newly added participant %d", moved, sid)

    def reassign_feedback(self, uid, old_spk, new_spk, mid=None):
        if self.state == "idle" or not self.meeting_id:
            return
        if mid is not None and mid != self.meeting_id:
            return
        if old_spk is None or old_spk == new_spk or old_spk < 0 or new_spk < 0:
            return
        rec = self.live_embs.get(uid)
        if rec:
            emb, dur = rec
            if dur >= SPK_MIN_DUR:
                self.speakers.unlearn(emb, old_spk)
                self.speakers.learn(emb, dur, new_spk, False)
        roster_changed = new_spk not in self.roster
        self.roster.add(new_spk)
        left = db.query_one("SELECT COUNT(*) c FROM utterances WHERE meeting_id=? AND speaker_id=?",
                            (self.meeting_id, old_spk))["c"]
        if left == 0 and not self.speakers.is_named(old_spk):
            self.speakers.remove(old_spk)
            self.roster.discard(old_spk)
            db.execute("DELETE FROM meeting_anon_labels WHERE meeting_id=? AND speaker_id=?",
                       (self.meeting_id, old_spk))
            roster_changed = True
            log.info("empty anonymous speaker %d removed after reassign", old_spk)
        if roster_changed:
            bus.publish({"type": "roster"}, store=False)

    def _undo_bind_voice(self, member_id):
        if member_id not in self.bind_backup:
            return
        left = db.query_one("SELECT COUNT(*) c FROM utterances WHERE meeting_id=? AND speaker_id=?",
                            (self.meeting_id, member_id))["c"]
        if left:
            return
        self.speakers.restore(member_id, self.bind_backup.pop(member_id))
        log.info("voiceprint of member %s restored to its pre-bind state", member_id)

    def new_anon_speaker(self):
        if self.state == "idle" or not self.meeting_id:
            return None
        sid = db.insert("speakers", {"created_at": db.now()})
        with self.lock:
            self.roster.add(sid)
        name = self.disp(sid)
        bus.publish({"type": "roster"}, store=False)
        return {"id": sid, "name": name}

    def detach_speaker(self, member_id):
        if self.state == "idle" or not self.meeting_id or member_id is None or member_id < 0:
            return {"error": "not live"}
        mid = self.meeting_id
        rows = db.query("SELECT id FROM utterances WHERE meeting_id=? AND speaker_id=? AND COALESCE(unsure, 0) = 0",
                        (mid, member_id))
        new_sid = db.insert("speakers", {"created_at": db.now()})
        for r in rows:
            rec = self.live_embs.get(r["id"])
            if rec:
                emb, dur = rec
                if dur >= SPK_MIN_DUR:
                    self.speakers.unlearn(emb, member_id)
                    self.speakers.learn(emb, dur, new_sid, False)
        db.execute("UPDATE utterances SET speaker_id=? WHERE meeting_id=? AND speaker_id=? AND COALESCE(unsure, 0) = 0",
                   (new_sid, mid, member_id))
        self._undo_bind_voice(member_id)
        with self.lock:
            self.roster.discard(member_id)
            self.roster.add(new_sid)
        old_name, new_name = self.speakers.name(member_id), self.disp(new_sid)
        self.refresh_topic_labels(old_name, new_name)
        if self._recalc_cap(mid):
            self._pub_state()
        bus.publish({"type": "speaker_merge", "from": member_id, "to": new_sid,
                     "name": new_name, "named": False})
        bus.publish({"type": "roster"}, store=False)
        log.info("detached %d utterances: speaker %s -> %s (this meeting)", len(rows), member_id, new_sid)
        return {"ok": True, "id": new_sid, "name": new_name, "moved": len(rows)}

    def reassign_speaker(self, old_spk, new_spk):
        if self.state == "idle" or not self.meeting_id:
            return {"error": "not live"}
        if old_spk == new_spk or old_spk < 0 or new_spk < 0:
            return {"error": "bad target"}
        mid = self.meeting_id
        old_name, new_name = self.disp(old_spk), self.disp(new_spk)  # as on screen and in the topics
        rows = db.query("SELECT id FROM utterances WHERE meeting_id=? AND speaker_id=? AND COALESCE(unsure, 0) = 0",
                        (mid, old_spk))
        moved = 0
        for r in rows:
            rec = self.live_embs.get(r["id"])
            if rec:
                emb, dur = rec
                if dur >= SPK_MIN_DUR:
                    self.speakers.unlearn(emb, old_spk)
                    self.speakers.learn(emb, dur, new_spk, False)
            moved += 1
        db.execute("UPDATE utterances SET speaker_id=? WHERE meeting_id=? AND speaker_id=? AND COALESCE(unsure, 0) = 0",
                   (new_spk, mid, old_spk))
        self._undo_bind_voice(old_spk)
        self.roster.add(new_spk)
        self.roster.discard(old_spk)
        self.refresh_topic_labels(old_name, new_name)
        meetings.drop_empty_anon_label(mid, old_spk, store=self.speakers)
        bus.publish({"type": "speaker_merge", "from": old_spk, "to": new_spk,
                     "name": new_name})
        bus.publish({"type": "roster"}, store=False)
        log.info("reassigned %d utterances: speaker %s -> %s (this meeting)", moved, old_spk, new_spk)
        return {"ok": True, "moved": moved, "name": new_name}

    def spk_suggest_decision(self, spk, member, accept):
        self.suggest_done.add((spk, member))
        if not accept or NOBODY in (spk, member):
            bus.publish({"type": "spk_suggest_clear", "spk": spk})  # or a reload asks again
            return {"ok": True}
        old_label = self.disp(spk)
        self.bind_speaker(spk, member)
        name = self.speakers.name(member)
        self.refresh_topic_labels(old_label, name)
        bus.publish({"type": "spk_suggest_clear", "spk": spk})
        return {"ok": True, "name": name}

    def refresh_topic_labels(self, old_name, new_name, mid=None):
        mid = mid or self.meeting_id
        if not mid or not old_name or old_name == new_name:
            return
        changed = meetings.replace_topic_label(mid, old_name, new_name)
        if mid != self.meeting_id or not changed:
            return
        for t in db.query("SELECT * FROM topics WHERE meeting_id=?", (mid,)):
            if t["id"] not in changed:
                continue
            s = datetime.datetime.fromtimestamp(t["start_ts"] or self.meeting_started)
            e = datetime.datetime.fromtimestamp(t["end_ts"] or self.meeting_started)
            bus.publish({"type": "topic", "topic_id": t["id"], "merged": True,
                         "range": f"{s:%H:%M}~{e:%H:%M}", "title": t["title"], "title_src": t["title_src"] or "",
                         "points": json.loads(t["points"] or "[]")})

    def set_roster_lock(self, on: bool):
        with self.lock:
            self.roster_locked = bool(on)
        self._pub_state()
        bus.publish({"type": "roster"}, store=False)

    def set_auto_end(self, on: bool):
        with self.lock:
            self.cur_auto_end = bool(on)
            if on:
                self.last_activity = time.time()
        self._pub_state()

    def set_translate(self, on: bool):
        with self.lock:
            self.cur_translate = bool(on)
            if self.meeting_id:
                db.execute("UPDATE meetings SET translate_on=? WHERE id=?",
                           (int(on), self.meeting_id))
        self._pub_state()

    def set_mic(self, on: bool):
        with self.lock:
            self.cur_mic = bool(on)
            self.mic_since = time.monotonic()
            if not on:
                self.mic_problem = None
            mid = self.meeting_id
            absent = self.mic_absent and mid is not None
        if absent:
            # Turned off, nothing that is wanted is missing; turned on, it is.
            self.sound_note(mid, "mic-missing" if on else "mic-unwanted")
        self._pub_state()

    COMPUTER_GAPS = ("waiting", "denied", "unsure", "lost", "stuck", "still_silent")
    # And those after which what the microphone hears may be the other side out of the speakers.
    # Not "unsure": a check that could not tell is no sign that what was confirmed broke.
    UNHAD = ("waiting", "denied", "lost", "stuck", "still_silent", "reconnecting")

    def sound_note(self, mid, word):
        """A word from the capture about sound that is missing or back. What was missed
        stays on the meeting's record: it is never shown as whole."""
        if word.startswith("check:"):  # what the capture measured, for the log
            if mid == self.meeting_id:
                levels_log.info("meeting %s sound %s", mid, word[:300])
                if word.startswith("check: others="):  # and what the one sentence goes by
                    with self.lock:
                        self.others_playing = word.endswith("=1")
                elif word.startswith("check: confirmed="):
                    with self.lock:
                        self._note_confirmed(mid, word.endswith("=1"))
            return
        with self.lock:
            if mid != self.meeting_id:
                return
            gaps = self.sound_gaps.setdefault(mid, set())
            kind = word[len("computer-"):].replace("-", "_") if word.startswith("computer-") else None
            was = self.sound_now["computer"]
            explained = self._silence_explained()
            if kind in self.UNHAD:  # said of the computer's sound: whatever the capture said before
                self._note_confirmed(mid, False)
            if kind == "gap":  # for the record only: nothing on screen, no window brought up
                if self.state == "paused":
                    return  # nothing is being recorded then anyway
                gaps.add(kind)
            elif kind == "silent":  # a maybe: said once, nothing marked as missing
                if mid in self.silent_said:
                    return
                self.silent_said.add(mid)
                self.sound_now["computer"] = kind
            elif kind == "reconnecting":  # being built again: nothing is known to be missing yet
                self.sound_now["computer"] = kind
            elif kind in self.COMPUTER_GAPS:
                self.sound_now["computer"] = kind
                if kind != "unsure":  # said, but it may only be quiet: not marked as missing
                    gaps.add(kind)
            elif word == "computer-ok":
                self.sound_now["computer"] = ""
            elif word == "mic-missing":
                self.mic_absent = True
                if not self.cur_mic:
                    return  # the person turned it off: nothing is missing that was wanted
                self.sound_now["microphone"] = "missing"
                gaps.add("microphone")
            elif word in ("mic-ok", "mic-unwanted"):
                self.mic_absent = self.mic_absent and word == "mic-unwanted"
                self.sound_now["microphone"] = ""
            elif word == "screen-chosen":  # the person's press: screen recording from here on
                self.sound_now["computer"] = ""
            else:
                return
            if explained and not self._silence_explained() and self.capture_seen is not None:
                self.capture_seen = time.monotonic()  # answered just now: the sound has yet to come
            missing = sorted({"microphone" if gap == "microphone" else "computer" for gap in gaps})
            if kind == "still_silent":
                levels_log.warning("meeting %s: the computer's sound is not being recorded, %.0f s in", mid,
                                   self.sound.recorded())
            elif was == "still_silent" and not self.sound_now["computer"]:
                levels_log.info("meeting %s: the computer's sound is recorded again, %.0f s in", mid, self.sound.recorded())
        try:
            db.update("meetings", mid, {"missing_audio": ",".join(missing)})
        except Exception:
            log.exception("could not note the missing sound of meeting %s", mid)
        self._pub_state()
        if self.sound_trouble:
            self.sound_trouble(mid, word)

    def tell_shell(self):
        """While any meeting records or is paused, the Mac app shows that Deban is at
        work, and which of the two. Read and said under one lock, so two threads cannot
        leave the older word last."""
        if os.environ.get("MC_SHELL_WINDOW") != "1" or not shell.from_app():
            return
        with self._shell_lock:
            word = ("idle" if self.meeting_id is None else "paused" if self.state == "paused"
                    else "textonly" if self.room_stop else "recording")  # textonly: no sound kept for lack of room
            began = self._shell_word == "idle"
            if word != self._shell_word:
                self._shell_word = word
                shell.tell_app(word)
            if word != "idle":
                language = localization.language()
                if began and word != "textonly":  # once for each meeting, whoever began it
                    shell.tell_app("began-" + language)
                elif began or language != self._shell_language:  # changed with the meeting going
                    shell.tell_app("speak-" + language)  # "a recording has started" is not said of this one
                self._shell_language = language

    def forget_unsaved(self):
        """The person closed the warning."""
        self.unsaved_recording = None
        partial_audio.note_unsaved(None)
        self._pub_state()

    def _bring_back_unsaved(self):
        """A warning nobody has closed, from before this start. Done with when the
        meeting is gone, or its whole recording could be made from the copy."""
        note = partial_audio.unsaved_note()
        if not note:
            return
        mid = note["meeting_id"]
        there = db.query_one("SELECT 1 x FROM meetings WHERE id=?", (mid,))
        whole = not note.get("partial") and db.query_one("SELECT 1 x FROM audio_segments WHERE meeting_id=?", (mid,))
        copies = partial_audio.with_sound()
        row = db.query_one("SELECT * FROM meetings WHERE id=?", (mid,))
        if there and note["warning"] == "not_recorded" and row.get("recording_saved_to") \
                and db.query_one("SELECT 1 x FROM audio_segments WHERE meeting_id=?", (mid,)):
            # Its first part is a recording now: not "unsaved", but how far it goes.
            self.unsaved_recording = {**note, "reached": row["recording_saved_to"]}
        elif there and mid in self.unrecovered_ids and mid in copies:
            # Its copy could not be made into the recording yet. All of it there, the
            # count of those (unrecovered) says so; only the first part, this does.
            if note.get("partial") or copies[mid]:
                self.unsaved_recording = {**note, "partial": True}
                self.told_in_part.add(mid)
            else:
                partial_audio.note_unsaved(None)
        elif there and not whole:
            self.unsaved_recording = note
        else:
            partial_audio.note_unsaved(None)

    def _sound_at_risk(self):
        """What the window says about recordings: the running one has no copy on
        disk, an earlier one could not be recovered, or one could not be written."""
        running = self.state != "idle"
        # Told once: where 1.0.4's notice about a meeting is up, ours waits behind it,
        # and shows where that notice cannot tell, at a later start for one.
        ours = self.unsaved_recording
        if ours and ours["meeting_id"] in self.recording_notices:
            ours = None
        warning = ours["warning"] if ours else ""
        copy = self.copy_of(ours["meeting_id"]) if warning else ""
        if copy:  # not to be called unsaved while the copy is there
            warning = "in_copy_part" if copy == "part" or ours.get("partial") else "in_copy"
        if warning not in ("", "in_copy") and self.recording_held(ours["meeting_id"]):
            warning = "held"  # said instead: free up room, and do not quit until it is saved
        reached = ours.get("reached") if warning == "not_recorded" else None
        if reached:
            warning = "saved_up_to"
        return {"not_saved": warning, "saved_up_to": reached,
                "sound": dict(self.sound_now) if running else {"computer": "", "microphone": ""},
                "copy_stopped": bool(running and self.cur_record and not self.room_stop and self.recorder.unprotected),
                "disk_low": self.room_low, "room_stop": self._room_stop_now() if running else None,
                "stop_line_mb": disk_room.STOP_LINE // 10**6,
                "unrecovered": self._unrecovered_count()}

    def _unrecovered_count(self):
        """Meetings in the list whose sound is still only a copy. One in Recently
        deleted is not counted; restored, it is again."""
        left = self.unrecovered_ids & partial_audio.held() - self.told_in_part if self.unrecovered_ids else set()
        if not left:
            return 0
        try:
            return len(left - {r["ref_id"] for r in db.query("SELECT ref_id FROM trash WHERE kind='meeting'")})
        except Exception:
            return len(left)

    # A microphone that is open delivers all the time, silence included.
    MIC_SILENT_SEC = 10.0

    def check_mic(self, mid, problem):
        """Say when the user's voice is not being recorded, and when it is again.

        `problem` is what the capture reports itself; frames that stopped coming,
        or never came, are noticed here."""
        with self.lock:
            if mid != self.meeting_id or self.state != "recording":
                return
            if not self.cur_mic:
                problem = None
            elif problem is None and time.monotonic() - max(self.mic_seen or 0.0, self.mic_since) > self.MIC_SILENT_SEC:
                problem = "unavailable"
            if problem == self.mic_problem:
                return
            self.mic_problem = problem
        if problem:
            log.warning("meeting %s: the microphone is not being recorded (%s)", mid, problem)
        bus.publish({"type": "state", "mic_problem": problem}, store=False)
        with self.lock:
            self._note_notice()

    def _hear(self, samples):
        """Note the first sound from the computer. Called with the lock held."""
        if not self.sys_heard and len(samples) and float(np.abs(samples).max()) > SOUND_FLOOR:
            self.sys_heard = True
            bus.publish({"type": "state", "sys_heard": True}, store=False)

    # --- what is said about the sound ---

    def _watch_sound(self):
        if self._sound_watching:
            return
        self._sound_watching = True
        # Only in the Mac app, which captures the sound itself.
        if sys.platform == "darwin" and os.environ.get("MC_AUDIO_FIFO"):
            from . import mac_lid
            self.lid_reader = mac_lid.read

        def loop():
            while True:
                try:
                    self._sound_tick()
                except Exception:
                    log.exception("could not look after what is said about the sound")
                time.sleep(1.0)
        threading.Thread(target=loop, daemon=True, name="sound-watch").start()

    def _sound_tick(self):
        """Time passes, the lid opens or shuts: what is to be said may change."""
        if self.sound.clock() - self._lid_looked >= LID_SEC:
            self._look_at_lid()
        with self.lock:
            self._after_sound()

    def _look_at_lid(self):
        if not self.lid_reader:
            return
        self._lid_looked = self.sound.clock()
        try:
            self.lid_closed = bool(self.lid_reader())
        except Exception:
            self.lid_reader = None
            self.lid_closed = False
            log.exception("could not look at the lid")

    def _after_sound(self):
        """Called with the lock held."""
        if self.state == "recording":
            line = self.sound.line(self.cur_mic)
            if line:
                levels_log.info(line)
        self._note_notice()

    def _choose_notice(self):
        if self.meeting_id is None or self.state == "idle":
            return "lid_closed" if self.lid_closed and config.get("mic_enabled") else None
        voice = self.sound.voiced or any(getattr(vad, "started", None) is not None
                                         for vad in getattr(self, "vads", {}).values())
        return sound_watch.choose(
            lid=self.lid_closed, computer=self.sound_now["computer"],
            mic_missing=bool(self.sound_now["microphone"] or self.mic_problem), mic_on=self.cur_mic,
            others=self.others_playing,
            recorded=self.sound.recorded(), computer_heard=self.sys_heard, mic_heard=self.sound.mic_heard,
            captions=self.sound.captions, voice=voice)

    def _note_notice(self):
        """Tell the window when the sentence changes. Called with the lock held."""
        notice = self._choose_notice()
        if notice != self.sound_notice:
            self.sound_notice = notice
            self._log_notice(notice)
            bus.publish({"type": "state", "sound_notice": notice}, store=False)

    def _log_notice(self, notice):
        """Which sentence was up, and when: what the person was told can be read back."""
        if notice != self._notice_logged:
            self._notice_logged = notice
            when = f" t={round(self.sound.recorded())}" if self.meeting_id is not None and self.state != "idle" else ""
            levels_log.info("meeting %s sound notice=%s%s", self.meeting_id, notice or "none", when)

    def sound_channels(self):
        """Each channel's loudness now and whether it is being heard, for the connected
        app. Nothing of the sound itself. Empty for a channel that is turned off."""
        with self.lock:
            recorded, computer, out = self.sound.recorded(), self.sound_now["computer"], {}
            microphone_wrong = (self.lid_closed or bool(self.sound_now["microphone"] or self.mic_problem)
                                or (not self.sound.mic_heard and recorded >= sound_watch.MIC_SILENT_SEC))
            states = {"microphone": ("mic", "no" if microphone_wrong else "yes" if self.sound.mic_heard else "notYet"),
                      "computer": ("sys", "no" if computer or (not self.sys_heard and recorded >= sound_watch.NO_COMPUTER_SEC)
                                   else "yes" if self.sys_heard else "notYet")}
            for name, (channel, heard) in states.items():
                if name == "microphone" and not self.cur_mic:
                    continue
                level = self.sound.level(channel)
                out[name] = {"heard": heard} if level is None else {"level": level, "heard": heard}
            return out

    def _pause_mark(self, paused):
        """The capture is in another process: a mark beside its pipe says the meeting is
        paused, so that it builds nothing again meanwhile."""
        fifo = os.environ.get("MC_AUDIO_FIFO")
        if not fifo:
            return
        try:
            if paused:
                os.close(os.open(fifo + ".paused", os.O_WRONLY | os.O_CREAT, 0o600))
            else:
                os.unlink(fifo + ".paused")
        except FileNotFoundError:
            pass
        except OSError as error:
            log.warning("could not mark the pause for the capture: %s", describe(error))

    @property
    def can_record(self):
        return self.ready and not self.asr_loading and self.asr.engine is not None and not self.asr_error

    def _pub_state(self):
        self.sound_notice = self._choose_notice()
        self._log_notice(self.sound_notice)
        bus.publish({"type": "state", "mode": self.state, "ready": self.can_record, "asr_loading": self.asr_loading, "asr_error": self.asr_error,
                     "asr_error_reason": self.asr_error_reason,
                     "voice_model_altered": self.speaker_model_altered,
                     "models_waiting": self.models_waiting, "boot_error": self.boot_error, "tidying": self.tidying,
                     "upgrading_since": self.upgrading_since,
                     "undeleted": erased_files.count(), "archiving": sorted(self.archiving_ids),
                     "summarizing": sorted(self.summarizing),
                     "unsaved": len(self.unsaved), "quitting": self.quitting, "unfinished": self.unfinished(),
                     "meeting_id": self.meeting_id, "paused_by_app": self.paused_by_app, "llm_on": self.llm.available,
                     **self._sound_at_risk(), "llm_error": self.llm.check_error,
                     "sound_notice": self.sound_notice,
                     "recording_lost": self._lost_notices(),
                     "ai_notice_pending": self.llm.notice_pending,
                     "translate": self.cur_translate, "mic": self.cur_mic,
                     "sys_heard": self.sys_heard, "mic_problem": self.mic_problem, "llm_local": self.llm.local,
                     "auto_end": self.cur_auto_end, "roster_locked": self.roster_locked,
                     "plugin_lang": config.panel_language(),
                     "pauses": [dict(span) for span in self.pause_spans] if self.meeting_id else [],
                     "started_at": self.meeting_started, "title": self.live_title()}, store=False)

    def live_title(self):
        if not self.meeting_id or not self.meeting_started:
            return ""
        try:
            cur = (db.query_one("SELECT title FROM meetings WHERE id=?", (self.meeting_id,)) or {}).get("title") or ""
        except Exception as e:  # the state still has to be told, above all when the database is failing
            log.warning("title of meeting %s not read: %s", self.meeting_id, describe(e))
            cur = ""
        return cur or self._fallback_title(datetime.datetime.fromtimestamp(self.meeting_started), lang=self.title_lang)

    def src_lang_name(self, mid):
        code = str(config.get("src_lang") or "ja")
        return LANG_NAMES.get(code[:2], "the meeting language")

    @staticmethod
    def _fallback_title(dt, orphan=False, lang=None):
        lang = lang or config.title_language()
        stamp = f"{dt:%Y-%m-%d %H:%M}"
        if lang == "ja":
            return f"会議 {stamp}" + ("（正常終了せず）" if orphan else "")
        if lang == "en":
            return f"Meeting {stamp}" + (" (not closed properly)" if orphan else "")
        if lang == "zh-Hant":
            return f"會議 {stamp}" + (" (未正常結束)" if orphan else "")
        return f"会议 {stamp}" + (" (未正常结束)" if orphan else "")

    FB_STEP = {"should": -0.02, "no": 0.01, "good": -0.01, "bad": 0.02}
    FB_SIGN = {"should": 1, "no": -1, "good": 1, "bad": -1}
    NM_BUMP_MIN, NM_BUMP_MAX = -0.08, 0.05

    def _adaptive_bumps(self):
        rows = db.query("""SELECT lane, verdict, created_at AS at FROM near_misses WHERE verdict IS NOT NULL AND lane != ''
                           UNION ALL
                           SELECT lane, verdict, created_at AS at FROM interventions WHERE verdict IS NOT NULL AND lane != ''
                           ORDER BY at DESC LIMIT 300""")
        seen, bumps, bias = {}, {}, {}
        for r in rows:
            lane = r["lane"]
            if seen.get(lane, 0) >= 30 or r["verdict"] not in self.FB_STEP:
                continue
            seen[lane] = seen.get(lane, 0) + 1
            bumps[lane] = bumps.get(lane, 0.0) + self.FB_STEP[r["verdict"]]
            bias[lane] = bias.get(lane, 0) + self.FB_SIGN[r["verdict"]]
        bumps = {k: round(max(self.NM_BUMP_MIN, min(self.NM_BUMP_MAX, v)), 3) for k, v in bumps.items() if abs(v) >= 0.005}
        if bumps:
            log.info("adaptive lane bumps: %s (bias %s)", bumps, bias)
        return bumps, bias

    def _extract_meeting_terms(self, mid):
        if not self.llm.available:
            return
        parts = []
        if self.cur_brief:
            parts.append(self.cur_brief)
        if self.series_digest:
            parts.append(self.series_digest)
        for r in db.query("""SELECT k.text FROM meeting_contexts mc
                             JOIN context_chunks k ON k.context_id = mc.context_id
                             WHERE mc.meeting_id=? AND k.seq < 3
                             ORDER BY COALESCE(mc.priority, 1) DESC, k.seq LIMIT 12""", (mid,)):
            parts.append(r["text"])
        if not parts:
            return
        try:
            data = self.llm.chat_json(
                "Extract up to 30 proper names, products, projects, people and abbreviations likely "
                "to be spoken in this meeting, preserving their original spelling. Extract any user-defined "
                "alert instructions as rules with a description and 5 to 10 relevant keywords likely to occur "
                "in Japanese, Chinese and English. Return only JSON: "
                '{"terms": [...], "rules": [{"desc": "...", "keywords": ["..."]}]}. '
                "Use empty arrays when no items are found.",
                "\n---\n".join(parts)[:6000], max_tokens=1200, role="classifier")
            data = answers.mapping(data, "terms answer")
            terms = answers.strings(data, "terms")[:30]
            rules = []
            for r in answers.entries(data, "rules"):
                r = answers.mapping(r, "rules[]")
                desc = answers.text(r, "desc").strip()
                kws = [k for k in answers.strings(r, "keywords") if usable_kw(k)][:10]
                if desc and kws:
                    rules.append({"desc": desc, "keywords": kws})
        except Exception:
            log.exception("term extraction failed")
            return
        if self.meeting_id == mid:
            if terms:
                self.meeting_terms = terms
                self.asr.set_glossary(glossary.load() + terms)
                log.info("meeting terms extracted: %d", len(terms))
            if rules:
                self.meeting_rules = rules[:8]
                log.info("meeting alert rules: %d", len(self.meeting_rules))

    def _refine_topics(self, mid):
        if not self.llm.available:
            return
        rows = db.query("SELECT id, start_ts, end_ts, title, points FROM topics "
                        "WHERE meeting_id=? ORDER BY id", (mid,))
        if len(rows) < 2:
            return
        lines = "\n".join(
            f"id={r['id']} [{datetime.datetime.fromtimestamp(r['start_ts']):%H:%M}] "
            f"{r['title']}: {_pts_line(json.loads(r['points'] or '[]'), with_uid=True)}" for r in rows)
        data = self.llm.chat_json(localization.localized_prompt("refine", REFINE_TOPICS_SYS_TMPL, out=out_name(), src=self.src_lang_name(self.meeting_id)),
                                  lines, max_tokens=2500, role="summary")
        groups = answers.entries(answers.mapping(data, "refined topics"), "topics")
        by_id = {r["id"]: r for r in rows}
        valid_uids = {r["id"] for r in db.query(
            "SELECT id FROM utterances WHERE meeting_id=?", (mid,))}
        seen, clean = set(), []
        for g in groups:
            try:
                ids = [int(i) for i in (g.get("ids") or [])]
                ids_ok = [int(i) for i in ids if int(i) in by_id]
                title = _clean_title(answers.text(g, "title"), fallback=(by_id[ids_ok[0]]["title"] if ids_ok else ""))
                points = _norm_points(g, valid_uids)
            except Exception:
                return
            if not ids or not title or not points:
                return
            if any(i not in by_id or i in seen for i in ids):
                return
            seen.update(ids)
            clean.append((ids, title, points, answers.text(g, "title_src").strip()))
        if not clean or len(seen) < max(1, len(rows) // 3):
            return
        if len(rows) >= 4:
            if len(clean) < max(2, len(rows) // 3):
                log.warning("topic refine over-merged (%d -> %d), keeping live version",
                            len(rows), len(clean))
                return
            if any(len(ids) > max(2, len(rows) // 2) for ids, _, _ in clean):
                log.warning("topic refine has an oversized merge group, keeping live version")
                return
        for ids, title, points, title_src in clean:
            keep = ids[0]
            start = min(by_id[i]["start_ts"] or 0 for i in ids)
            end = max(by_id[i]["end_ts"] or 0 for i in ids)
            db.execute("UPDATE topics SET title=?, title_src=?, points=?, start_ts=?, end_ts=? WHERE id=?", (title, title_src, db.to_json(points), start, end, keep))
        drop = [r["id"] for r in rows if r["id"] not in {g[0][0] for g in clean}]
        if drop:
            ph = ",".join("?" * len(drop))
            db.execute(f"DELETE FROM topics WHERE id IN ({ph})", tuple(drop))
        log.info("topics refined: %d -> %d", len(rows), len(clean))

    def _summary_or_reason(self, mid, brief, named=None):
        """The summary, and why there is none when one was due."""
        try:
            return (*self._final_summary(mid, brief=brief, named=named), "")
        except LLMUnavailable as e:
            log.warning("final summary failed: %s", describe(e))
            return [], [], [], str(e)
        except Exception as e:
            log.error("final summary failed: %s", describe(e))
            return [], [], [], "internal"

    def retry_summary(self, mid):
        """Start making the summary of a saved meeting again. Returns "" once started, else why not."""
        meeting = db.query_one("SELECT status FROM meetings WHERE id=?", (mid,))
        if not meeting:
            return "not_found"
        if not self.llm.available:
            return "notice_required" if self.llm.notice_pending else self.llm.check_error or "missing_connection"
        if self._unsaved_of(mid):
            return "lines_unsaved"
        with self.lock:
            if meeting["status"] != "done" or mid in self.summarizing or mid in self.archiving_ids:
                return "busy"
            self.summarizing.add(mid)
        self._pub_state()
        # Not on the request: a long summary would outlast what a window waits for.
        threading.Thread(target=self._summarize_again, args=(mid,), daemon=True, name="summary-retry").start()
        return ""

    def _summarize_again(self, mid):
        try:
            self.llm.set_meeting_ctx(mid)
            notes = (db.query_one("SELECT notes FROM meetings WHERE id=?", (mid,)) or {}).get("notes") or ""
            named = {}
            summary, todos, decisions, reason = self._summary_or_reason(mid, notes, named)
            if reason:
                db.update("meetings", mid, {"summary_error": reason})
                return
            if summary or todos or decisions:  # too few lines leave what is there as it is
                db.execute("UPDATE meetings SET summary=?, todos=?, decisions=? WHERE id=?",
                           (db.to_json(summary), db.to_json(todos), db.to_json(decisions), mid))
            if named.get("title"):
                # Not "": that is also every meeting of an earlier version, whose title stays.
                titles.write(mid, named["title"], "ai", over=("auto", "ai"))
            db.update("meetings", mid, {"summary_error": ""})
            self._translate_summary_later(mid)
        except Exception as e:
            log.error("could not make the summary of meeting %s again: %s", mid, describe(e))
        finally:
            self.llm.set_meeting_ctx(None)
            self.summarizing.discard(mid)
            bus.publish({"type": "meeting_updated", "meeting_id": mid}, store=False)
            self._pub_state()

    def _final_summary(self, mid, brief=None, named=None):
        """Raises LLMUnavailable when a summary was due and none came. The title that
        comes with it is put in `named`."""
        brief = self.cur_brief if brief is None else brief
        utts = db.query("""SELECT id, speaker_id, unsure, text, corrected_text
                           FROM utterances WHERE meeting_id=? ORDER BY start_time""", (mid,))
        if len(utts) < 3:
            return [], [], []
        if not self.llm.available:
            if self.llm.connection is None or self.llm.notice_pending:
                return [], [], []  # no AI was asked for
            raise LLMUnavailable(self.llm.check_error or "connection_error")
        topics = db.query("SELECT title, points FROM topics WHERE meeting_id=? ORDER BY id", (mid,))
        parts = []
        if brief:
            parts.append("=== Meeting brief ===\n" + brief[:500])
        if topics:
            parts.append("=== Topic summaries ===\n" + "\n".join(
                f"{t['title']}: {_pts_line(json.loads(t['points']))}" for t in topics))
        labels = meetings.speaker_labels(mid)
        def who(u):
            if u["unsure"]:
                return config.unsure_label()
            return labels.get(u["speaker_id"], self.speakers.name(u["speaker_id"]))
        parts.append("=== Transcript ===\n" + "\n".join(
            f"#{u['id']} {who(u)}: {u['corrected_text'] or u['text']}" for u in utts[-400:]))
        unsure = {u["id"] for u in utts if u["unsure"]}
        if unsure:
            parts.append(self._unsure_note())
        code = config.ai_title_language()
        title_lang = "Traditional Chinese" if code == "zh-Hant" else LANG_NAMES.get(code[:2], "the meeting language")
        system = localization.localized_prompt("final", FINAL_SYS_TMPL, out=out_name(), src=self.src_lang_name(mid),
                                               title_lang=title_lang)
        native = explain.native_language()
        limits = {"max_tokens": 2500}
        if native:
            system = f"{system}\n\n{explain.instructions('final', native)}"
            limits = {"max_tokens": 5000, "timeout": 90.0}
        data = self.llm.chat_json(system, "\n\n".join(parts), role="summary", **limits)
        data = answers.mapping(data, "summary answer")
        if not data:
            raise LLMUnavailable("no_usable_answer")
        if named is not None:
            named["title"] = titles.from_ai(answers.text(data, "title"))
        valid = {u["id"] for u in utts}
        names = self.reasoning._names()
        # Whatever was answered: nothing said by nobody knows whom is put on the person.
        theirs = {name.strip().lower() for name in
                  [config.get("self_name") or "", "Me", "我", "自分", *(config.get("my_names") or [])] if name.strip()}
        def norm(field):
            out = []
            for it in answers.entries(data, field):
                it = answers.entry(it, field + "[]")
                text = answers.text(it, "text").strip()
                if not text:
                    continue
                try:
                    uid = int(str(it.get("uid") or "0").lstrip("#") or 0)
                except Exception:
                    uid = None
                item = {"text": text, "uid": uid if uid in valid else None}
                if it.get("bare"):
                    item["bare"] = True  # kept and shown, but never remembered: see memory
                src = answers.text(it, "src").strip()
                if src and src != text:
                    item["src"] = src
                meaning = answers.text(it, "native").strip()
                if native and native_text.written_in(meaning, native, names):
                    item["native"] = meaning[:600]
                if owner := answers.text(it, "owner"):
                    if not (item["uid"] in unsure and owner.strip().lower() in theirs):
                        item["owner"] = owner[:30]
                out.append(item)
            return [x for x in out if x["text"]]
        return norm("summary"), norm("todos"), norm("decisions")

    @staticmethod
    def _unsure_note():
        label = config.unsure_label()
        return (f"Lines marked {label} were picked up by the microphone while it could not be told whether "
                "they are the user's or the other side coming out of the speakers. Never take them as what the "
                "user said, decided or promised, never make the user the owner of a to-do from them, and never "
                "learn from them what the user is called.")

    def _translate_summary_later(self, mid):
        if explain.native_language() and self.llm.available:
            threading.Thread(target=self._translate_summary, args=(mid,), daemon=True,
                             name="summary-translate").start()

    def _translate_summary(self, mid, batch=8):
        """The meeting is saved and shown first. Points without a usable
        explanation are then translated a few at a time and added to it."""
        native = explain.native_language()
        fields = ("summary", "decisions", "todos")
        columns = "SELECT summary, decisions, todos FROM meetings WHERE id=?"
        try:
            self.llm.set_meeting_ctx(mid)
            saved = db.query_one(columns, (mid,)) or {}
            wanted = list(dict.fromkeys(
                item["text"] for field in fields for item in json.loads(saved.get(field) or "[]")
                if item.get("text") and not item.get("native")))
            for start in range(0, len(wanted), batch):
                texts = wanted[start:start + batch]
                got = native_text.translate(self.llm, texts, native, self.reasoning._names(), timeout=60.0)
                meanings = {text: meaning for text, meaning in zip(texts, got) if meaning}
                row = db.query_one(columns, (mid,))
                if not row:  # deleted meanwhile
                    return
                if not meanings:
                    continue
                values = []
                for field in fields:
                    items = json.loads(row.get(field) or "[]")
                    for item in items:
                        if not item.get("native") and item.get("text") in meanings:
                            item["native"] = meanings[item["text"]]
                    values.append(db.to_json(items))
                db.execute("UPDATE meetings SET summary=?, decisions=?, todos=? WHERE id=?", (*values, mid))
                bus.publish({"type": "meeting_updated", "meeting_id": mid}, store=False)
        except Exception as e:
            log.warning("summary translation failed for meeting %s: %s", mid, describe(e))
        finally:
            self.llm.set_meeting_ctx(None)

    def _auto_end_loop(self):
        while True:
            time.sleep(10)
            try:
                self._auto_end_check()
            except Exception:
                log.exception("auto-end check failed")

    # --- whether a line on the microphone can be taken for the person's ---

    def _capture_says_whether_confirmed(self) -> bool:
        """The Mac app's capture says whether the computer's sound is confirmed to arrive.
        A browser and Windows do not check, and their lines are as they were."""
        return sys.platform == "darwin" and bool(os.environ.get("MC_AUDIO_FIFO"))

    def _note_confirmed(self, mid, confirmed):
        history = self.confirmations.get(mid)
        if history and history[-1][1] != confirmed:
            history.append((time.time(), confirmed))
            del history[1:-200]

    def _unconfirmed_during(self, mid, began, ended) -> bool:
        """At any time of a stretch of speech. Then what the microphone heard may have been
        the other side out of the speakers."""
        history = self.confirmations.get(mid)
        if not history:
            return False
        then = history[0][1]
        for when, confirmed in history:
            if when <= began:
                then = confirmed
            elif when <= ended and not confirmed:
                return True
        return not then

    def _silence_explained(self) -> bool:
        """No sound at all, for a reason the meeting has been told: macOS is still asking,
        or neither the computer's sound nor a microphone is to be had. The capture is there,
        and records as soon as it is answered."""
        computer = self.sound_now["computer"]
        return computer == "waiting" or (computer == "denied" and bool(self.sound_now["microphone"]))

    def _auto_end_check(self):
        if self.state == "idle":
            return
        mid = self.meeting_id
        if (self.capture_seen is not None and time.monotonic() - self.capture_seen > 45
                and self.state != "paused" and not self._silence_explained()):
            if self.end_meeting(expected_mid=mid, cut_off="interrupted"):
                bus.publish({"type": "notice", "text": "audio_lost"}, store=False)
            return
        mins = float(config.get("auto_end_min") or 0)
        if mins <= 0 or not self.cur_auto_end or not self.last_activity:
            return
        if time.time() - self.last_activity >= mins * 60:
            log.info("auto-ending meeting: %.0f min of silence", mins)
            bus.publish({"type": "notice", "text": "auto_ended"}, store=False)
            self.end_meeting(expected_mid=mid)

    def _outside_pauses(self, samples, gathered):
        """What of a piece from the page was not gathered while the meeting was paused,
        by when its last sample was: a piece may be long in coming."""
        if gathered is None:  # not from the page: nothing says when
            return samples
        start = gathered - len(samples) / SAMPLE_RATE
        keep = np.ones(len(samples), dtype=bool)
        for span in self.pause_spans:
            a = max(0, int((span["from"] - start) * SAMPLE_RATE))
            # A little past going on: what a microphone hands over was heard a moment earlier.
            b = max(0, int((span["to"] + 0.05 - start) * SAMPLE_RATE)) if span["to"] else len(keep)
            keep[a:b] = False
        return samples[keep]

    def receive_audio(self, mid, samples, gathered=None):
        with self.lock:
            if mid != self.meeting_id:
                return False
            self.capture_seen = time.monotonic()
            if self.state == "recording":
                samples = self._outside_pauses(samples, gathered)
                if not len(samples):
                    return True
                for index, channel in enumerate(("sys", "mic")):
                    audio = samples[:, index].copy()
                    if channel == "mic" and not self.cur_mic:
                        audio.fill(0)
                    if self.cur_record:
                        self.recorder.feed(channel, audio)
                    if channel == "sys":
                        self._hear(audio)
                    if channel == "sys" or self.cur_mic:
                        self.sound.feed(channel, audio)
                    self.vads[channel].feed(audio)
                self._after_sound()
            return True

    def receive_native_audio(self, mid, channel, samples):
        if channel not in ("sys", "mic"):
            return False
        with self.lock:
            if mid != self.meeting_id:
                return False
            self.capture_seen = time.monotonic()
            if channel == "mic":
                self.mic_seen = self.capture_seen
            if self.state == "recording":
                if channel == "sys":
                    self._hear(samples)
                if channel == "sys" or self.cur_mic:
                    self.sound.feed(channel, samples)
                self._after_sound()
                if self.cur_record:
                    expected = self._native_record_offset + max(0, int((time.monotonic() - self._native_record_anchor) * SAMPLE_RATE) - len(samples))
                    gap = expected - self._native_record_samples[channel]
                    if gap > SAMPLE_RATE // 4:
                        self.recorder.feed(channel, np.zeros(gap, dtype=np.float32))
                        self._native_record_samples[channel] += gap
                    if channel == "mic" and not self.cur_mic:
                        samples = np.zeros_like(samples)
                    self.recorder.feed(channel, samples)
                    self._native_record_samples[channel] += len(samples)
                if channel == "mic" and not self.cur_mic:
                    return True
                self.vads[channel].feed(samples)
            return True

    def _on_segment(self, channel, started_at, audio):
        self.sound.voiced = True
        with self._left_lock:
            self.segments_left += 1
        self.transcribe_q.put((self.meeting_id, channel, started_at, audio))

    def unfinished(self):
        """How many stretches of speech are not written down yet."""
        return self.segments_left + len(self.unsaved)

    def _asr_worker(self):
        while True:
            try:
                mid, channel, started_at, audio = self.transcribe_q.get(timeout=self.SAVE_AGAIN_SEC)
            except queue.Empty:
                if self.unsaved:
                    self._save_again()
                continue
            if mid is None:
                audio.set()
                continue
            self._counted_as_waiting = False
            try:
                self._process_segment(mid, channel, started_at, audio)
            except Exception:
                self.lines_dropped.add(mid)
                log.exception("asr segment failed")
            finally:
                if not self._counted_as_waiting:
                    self._one_recognised()
            if self.unsaved and time.monotonic() >= self._save_again_at:
                self._save_again()

    def _one_recognised(self):
        with self._left_lock:
            self.segments_left = max(0, self.segments_left - 1)

    def _save_again(self):
        try:
            self._save_unsaved()
        except Exception:  # this thread recognises everything that follows
            log.exception("could not try again to save lines")

    # A line the database will not take is tried again this often, for as long as
    # the app runs.
    SAVE_AGAIN_SEC = 2.0

    def _keep_line(self, line):
        """Writes a recognised line down. One the database will not take stays here
        and is tried again; it is on screen in the meantime."""
        row = line["row"]
        live = row["meeting_id"] == self.meeting_id
        if live:  # someone spoke, whether or not it can be written
            self.last_activity = time.time()
            self.sound.captions += 1
        if self.unsaved and time.monotonic() >= self._save_again_at:
            self._save_unsaved()
        # Behind any that are waiting, so that they are saved in the order spoken.
        if not self.unsaved and self._insert_line(line):
            self._line_saved(line)
            return
        line["temp"] = -next(self._unsaved_numbers)
        if not self.unsaved:
            self._save_again_at = time.monotonic() + self.SAVE_AGAIN_SEC
        self.unsaved.append(line)
        # Counted as waiting from here, not also as being recognised: telling the
        # state below can take as long as the database is locked.
        self._one_recognised()
        self._counted_as_waiting = True
        if live:
            bus.publish(self._caption(line, line["temp"], False))
            try:  # so that the echo of a line is recognised while it waits
                self._remember(line, line["temp"])
            except Exception:
                log.exception("echo check for a waiting line failed")
        self._pub_state()

    def _remember(self, line, uid):
        row = line["row"]
        entry = {"uid": uid, "ts": row["ts"], "spk": self._spk_of(row), "text": row["text"], "zh": "",
                 "lang": row["lang"] or None}
        line["entry"] = entry
        with self.lock:
            self.recent.append(entry)
            del self.recent[:-40]
        if entry["spk"] not in (SELF, UNSURE):
            self._late_echo_fix(entry)

    def _insert_line(self, line):
        try:
            line["uid"] = db.insert("utterances", line["row"])
            return True
        except Exception as e:
            log.warning("a line was not saved and is kept to try again: %s", describe(e))
            if not isinstance(e, sqlite3.IntegrityError):
                return False
        try:
            if db.query_one("SELECT 1 x FROM meetings WHERE id=?", (line["row"]["meeting_id"],)):
                return False
            # In Recently deleted: it goes there with the rest. Erased for good:
            # there is nothing left to keep it in.
            trash.keep_line(line["row"])
        except Exception as e:
            log.warning("a line of a deleted meeting is kept to try again: %s", describe(e))
            return False
        line["uid"] = None
        return True

    def _save_unsaved(self):
        saved = 0
        with self._unsaved_lock:
            while self.unsaved:
                line = self.unsaved[0]
                if not self._insert_line(line):
                    break
                self.unsaved.popleft()
                saved += 1
                self._line_saved(line)
        self._save_again_at = time.monotonic() + self.SAVE_AGAIN_SEC
        if saved:
            self._pub_state()
            if self.lines_saved:
                self.lines_saved()

    def _unsaved_of(self, mid):
        return sum(line["row"]["meeting_id"] == mid for line in list(self.unsaved))

    @staticmethod
    def _spk_of(row):
        """The speaker of a line as it is held here: the unknown one marked unsure in the
        database is told apart from an unknown voice of the other side."""
        return UNSURE if row.get("unsure") else row["speaker_id"]

    def _caption(self, line, uid, pending_tr):
        row = line["row"]
        spk = self._spk_of(row)
        return {"type": "utterance", "uid": uid, "spk": row["speaker_id"], **({"unsure": True} if row.get("unsure") else {}),
                "name": (config.get("self_name") or "") if spk == SELF else self.disp(spk),
                "named": self.speakers.is_named(spk), "lang": row["lang"],
                "off": round(row["start_time"], 2), "pending_tr": pending_tr,
                "ts": datetime.datetime.fromtimestamp(row["ts"]).strftime("%H:%M:%S"),
                "text": row["text"]}

    def _line_saved(self, line):
        """What follows a line being written. It is saved by now, so a failure here
        must not have it written again."""
        try:
            self._after_saving(line)
        except Exception:
            log.exception("a line was saved, but not everything that follows it was done")

    def _dropped(self, channel, audio, reason, **numbers):
        """A piece of speech that does not become a line: why, in numbers. Never its text."""
        peak = float(np.abs(audio).max()) if len(audio) else 0.0
        extra = "".join(f" {name}={value:.2f}" if isinstance(value, float) else f" {name}={value}"
                        for name, value in numbers.items())
        log.info("segment dropped channel=%s dur=%.1f peak=%.3f reason=%s%s", sound_watch.NAMES[channel],
                 len(audio) / SAMPLE_RATE, peak, reason, extra)

    def _process_segment(self, mid, channel, started_at, audio):
        dur = len(audio) / SAMPLE_RATE
        emb, spk, is_new, newcomer = None, SELF, False, False
        unsure = False  # a line on the microphone that may not be the person's
        live = (mid == self.meeting_id)
        ectx = None if live else self.ended_ctx.get(mid) or {}
        roster = self.roster if live else ectx.setdefault("roster", set())
        cap = (self.cur_max_spk if live else int(ectx.get("cap") or 0))
        if live:
            cap = max(1, len(roster), self.cur_max_spk) if self.roster_locked else 0
        mic_emb = None
        speaker_enabled = self.speaker_recognition_ready and consent.voiceprint_allowed()
        if channel == "mic":
            if not self.cur_mic:
                self._dropped(channel, audio, "microphone_off")
                return
            if dur < MIC_MIN_DUR:
                self._dropped(channel, audio, "too_short")
                return
            t0 = started_at.timestamp()
            sysv = self.vads.get("sys")
            overlap = sysv.speech_ratio(t0, t0 + dur) if sysv else 0.0
            if overlap >= ECHO_OVERLAP:
                self._dropped(channel, audio, "echo_of_computer", overlap=overlap)
                return
            known_to_be_theirs = False
            if speaker_enabled:
                try:
                    mic_emb = self.speakers.embed(audio.astype("float32"))
                    sim = self.speakers.similarity_to_known(mic_emb)
                    sim_me = self.speakers.similarity_to_self(mic_emb)
                    if sim >= float(config.get("spk_threshold")) and sim > sim_me:
                        self._dropped(channel, audio, "echo_of_known_voice", sim=sim, me=sim_me)
                        return
                    if self.speakers.self_n >= SELF_GATE_MIN_N and sim_me < SELF_GATE_SIM:
                        self._dropped(channel, audio, "not_my_voice", me=sim_me)
                        return
                    known_to_be_theirs = self.speakers.self_n >= SELF_GATE_MIN_N \
                        and sim_me >= float(config.get("spk_threshold")) and sim_me > sim
                except Exception:
                    pass
            if overlap > 0.1:
                mic_emb = None
            if self._unconfirmed_during(mid, t0, t0 + dur):
                unsure = not known_to_be_theirs     # unless the voice itself says who it is
                mic_emb = None                      # and nothing is learned from such a time
        else:
            spk = 0
            try:
                if speaker_enabled:
                    emb = self.speakers.embed(audio.astype("float32"))
                if emb is not None and self.cur_mic and self.speakers.self_n >= SELF_GATE_MIN_N:
                    micv = self.vads.get("mic")
                    t0 = started_at.timestamp()
                    mic_ov = micv.speech_ratio(t0, t0 + dur) if micv else 0.0
                    sim_me = self.speakers.similarity_to_self(emb)
                    if mic_ov >= ECHO_OVERLAP and sim_me >= max(0.55, float(config.get("spk_threshold")) + 0.1) \
                            and sim_me > self.speakers.similarity_to_known(emb):
                        self._dropped(channel, audio, "echo_of_own_voice", me=sim_me, overlap=mic_ov)
                        return
                if emb is not None:
                    spk, is_new, confident = self.speakers.match(emb, dur, roster=roster, cap=cap)
            except Exception:
                log.exception("speaker recognition failed; the line is kept without a speaker")
                emb, spk, is_new = None, 0, False
        src_cfg = config.get("src_lang") or "ja"
        lang_arg = src_cfg
        text, det = self.asr.transcribe(audio, language=lang_arg)
        if not text:
            self._dropped(channel, audio, getattr(self.asr, "last_drop", None) or "empty")
            return
        # Before anything compares, keeps or sends it, so that all of them have the same words.
        text = simplified.line(text, det)
        if channel == "mic":
            conf = getattr(self.asr, "last_conf", None) or {}
            if conf.get("no_speech", 0) > MIC_NO_SPEECH_MAX or conf.get("logprob", 0) < MIC_LOGPROB_MIN:
                self._dropped(channel, audio, "low_confidence", no_speech=conf.get("no_speech", 0),
                              logprob=conf.get("logprob", 0), chars=len(text))
                return
            import difflib
            now_ts = started_at.timestamp()
            for e in self.recent[-6:]:
                if e.get("spk") not in (SELF, UNSURE) and abs(e["ts"] - now_ts) <= 6.0 \
                        and difflib.SequenceMatcher(None, e["text"], text).ratio() >= ECHO_TEXT_SIM:
                    self._dropped(channel, audio, "echo_same_text", line=e["uid"])
                    return
        plain = re.sub(r"[\s、。，,.!?！？~ー〜…・]", "", text)
        if channel != "mic" and self.meeting_started and started_at.timestamp() - self.meeting_started > GREETING_GRACE_SEC \
                and _GREETING_RE.match(plain):
            self._dropped(channel, audio, "greeting_hallucination", into=started_at.timestamp() - self.meeting_started,
                          chars=len(text))
            return
        if len(plain) <= 2 or (dur < FILLER_MAX_DUR and FILLER_RE.match(text)) \
                or (len(plain) <= HIRA_ONLY_MAX and re.fullmatch(r"[\u3041-\u3096ー]+", plain)):
            self._dropped(channel, audio, "filler", chars=len(text))
            return
        if mic_emb is not None:
            try:
                self.speakers.learn_self(mic_emb, dur)
            except Exception:
                log.exception("own voiceprint not saved")
        if emb is not None:
            try:
                if is_new or confident:
                    spk = self.speakers.learn(emb, dur, spk, is_new)
                newcomer = spk not in roster
                roster.add(spk)
            except Exception:
                log.exception("voiceprint not saved")
                if is_new:
                    emb = None  # no speaker was made for it
        ts = started_at.timestamp()
        base = self.meeting_started if live else ectx.get("started")
        if base is None:
            try:
                base = (db.query_one("SELECT started_at FROM meetings WHERE id=?", (mid,)) or {}).get("started_at")
            except Exception:
                log.exception("start of meeting %s not known", mid)
        elif pauses := (self._pauses if live else ectx.get("pauses")):
            # The start moves on with every pause: not for a line from before one.
            base -= sum(gap for gone_on, gap in pauses if ts < gone_on)
        offset = max(0.0, ts - (base or ts))
        self._keep_line({"row": {"meeting_id": mid, "speaker_id": 0 if unsure else spk, "start_time": offset,
                                 "end_time": offset + dur, "ts": ts, "lang": det or "", "text": text,
                                 "unsure": int(unsure)},
                         "emb": emb, "dur": dur, "newcomer": newcomer, "temp": None,
                         "since": time.monotonic()})

    def _after_saving(self, line):
        row, emb, dur, newcomer = line["row"], line["emb"], line["dur"], line["newcomer"]
        uid, temp = line["uid"], line["temp"]
        if uid is None:
            bus.publish({"type": "utterance_delete", "uid": temp})
            return
        mid, ts, offset, text = (row[k] for k in ("meeting_id", "ts", "start_time", "text"))
        spk = self._spk_of(row)
        det = row["lang"] or None
        live = mid == self.meeting_id
        if temp is not None and not live:
            bus.publish({"type": "meeting_updated", "meeting_id": mid}, store=False)
        if live and emb is not None and newcomer:
            bus.publish({"type": "roster"}, store=False)
        if emb is not None and live:
            self.live_embs[uid] = (emb, dur)
            if len(self.live_embs) > 3000:
                for k in list(self.live_embs)[:500]:
                    del self.live_embs[k]
        entry = line.get("entry")  # there already if it was on screen while it waited
        if entry:
            entry["uid"] = uid
        if live:
            if not entry:
                self._remember(line, uid)
                entry = line["entry"]
            pending_tr = bool(self.llm.available and self.cur_translate)
            if temp is None:
                bus.publish(self._caption(line, uid, pending_tr))
            else:  # already on screen
                bus.publish({"type": "utterance_saved", "temp": temp, "uid": uid, "pending_tr": pending_tr})
            if (emb is not None and spk > NOBODY
                    and not self.speakers.is_named(spk) and dur >= SPK_MIN_DUR):
                bn = self.speakers.best_named(emb)
                if bn and bn[1] >= float(config.get("spk_threshold")):
                    key = (spk, bn[0])
                    if key not in self.suggest_done:
                        self.suggest_votes[key] = self.suggest_votes.get(key, 0) + 1
                        if self.suggest_votes[key] >= 2:
                            self.suggest_done.add(key)
                            bus.publish({"type": "spk_suggest", "spk": spk, "member": bn[0],
                                         "name": self.speakers.name(bn[0])})
        entry = entry or {"uid": uid, "ts": ts, "spk": spk, "text": text, "zh": "", "lang": det}
        if spk == SELF:
            self.rules.note_self_spoke()
        if self.llm.available:
            self.translate_q.put((mid, uid, entry, det))
            # Not for a line that was long in being saved: the moment has passed.
            if spk != SELF and live and time.monotonic() - line["since"] < self.ENGINE_STALE_SEC:
                wtext = self._window_text(spk, uid, offset, dur, text)
                self.scan_pending += 1
                feats = self.rules.features(wtext, spk, det, known_names=self.speakers.known_names())
                if feats["name_hit"] and not self.rules.name_in(text):
                    feats["name_hit"] = False
                cand, why = self.rules.candidate(feats)
                _c = getattr(self.asr, "last_conf", None) or {}
                log.info("utt #%s speaker=%s chars=%d | name=%s fuzzy=%d q=%s kw=%d problem=%s invite=%s ns=%.2f lp=%.2f",
                         uid, spk, len(wtext), int(feats["name_hit"]), int(bool(feats.get("name_fuzzy"))),
                         int(feats["question"]), len(feats["keywords"]), int(bool(feats.get("problem"))), int(feats["invite"]),
                         _c.get("no_speech", 0.0), _c.get("logprob", 0.0))
                bus.publish({"type": "debug", "kind": "utt", "at": time.time(), "uid": uid, "by": self.disp(spk), "text": wtext[-80:],
                             "name": bool(feats["name_hit"]), "fuzzy": feats.get("name_fuzzy") or "", "q": bool(feats["question"]),
                             "kw": feats["keywords"][:3], "problem": bool(feats.get("problem")), "invite": bool(feats["invite"])}, store=False)
                if not cand and self.meeting_rules:
                    low = wtext.lower()
                    for r in self.meeting_rules:
                        if any(k.lower() in low for k in r["keywords"]):
                            cand, why = True, "user_rule"
                            break
                if not cand and feats["keywords"] and not feats["question"] \
                        and time.time() - self.last_contrib_eval > CONTRIB_THROTTLE_SEC \
                        and time.time() - self.last_contrib_shown > CONTRIB_QUIET_SEC:
                    self.last_contrib_eval = time.time()
                    cand, why = True, "topic_keyword"
                if not cand and feats.get("problem") \
                        and time.time() - self.last_contrib_shown > CONTRIB_QUIET_SEC:
                    self.last_contrib_eval = time.time()
                    cand, why = True, "problem"
                if not cand and time.time() - self.last_mem_eval > 10:
                    try:
                        from . import memory as _mem
                        mfacts, _ = _mem.retrieve(wtext, mid, spk)
                    except Exception:
                        mfacts = []
                    if mfacts:
                        self.last_mem_eval = time.time()
                        cand, why = True, "memory"
                scan_iv = int(config.get("scan_interval_sec") or 0)
                if not cand and scan_iv > 0 and self.scan_pending >= 3 \
                        and time.time() - self.last_engine_at >= scan_iv:
                    cand, why = True, "scan"
                if cand and alerts_wanted():
                    log.info("candidate lane=%s: utt #%s, %d chars", why, uid, len(wtext))
                    bus.publish({"type": "debug", "kind": "candidate", "at": time.time(), "uid": uid, "lane": why, "text": wtext[-80:]}, store=False)
                    self.last_engine_at = time.time()
                    self.scan_pending = 0
                    if why in ("name", "user_rule"):
                        bus.publish({"type": "intervention_pre", "uid": uid, "kind": "RESPOND",
                                     "by": self.disp(spk), "question": wtext, "lane": why}, store=False)
                    self.engine_q.put((mid, uid, wtext, spk, why, time.time()))

    def _late_echo_fix(self, entry):
        import difflib
        victims = [e for e in self.recent[-10:]
                   if e.get("spk") in (SELF, UNSURE) and abs(e["ts"] - entry["ts"]) <= 8.0 and len(e["text"]) >= 6
                   and difflib.SequenceMatcher(None, e["text"], entry["text"]).ratio() >= ECHO_TEXT_SIM]
        for e in victims:
            if e["uid"] < 0:  # still waiting to be written: then it is not
                self.unsaved = collections.deque(x for x in self.unsaved if x["temp"] != e["uid"])
            else:
                db.execute("DELETE FROM utterances WHERE id=?", (e["uid"],))
            with self.lock:
                self.recent = [x for x in self.recent if x["uid"] != e["uid"]]
                self.topic_buffer = [x for x in self.topic_buffer if x["uid"] != e["uid"]]
            bus.publish({"type": "utterance_delete", "uid": e["uid"]})
            log.info("late echo removed: self #%s matches speaker %s #%s", e["uid"], entry["spk"], entry["uid"])

    def inject_self_utterance(self, text):
        mid = self.meeting_id
        if not mid or self.state != "recording" or not (text or "").strip():
            return None
        text = text.strip()[:300]
        ts = time.time()
        offset = max(0.0, ts - (self.meeting_started or ts))
        dur = max(1.0, len(text) / 5.0)
        uid = db.insert("utterances", {"meeting_id": mid, "speaker_id": SELF, "start_time": offset,
                                       "end_time": offset + dur, "ts": ts, "lang": "", "text": text})
        entry = {"uid": uid, "ts": ts, "spk": SELF, "text": text, "zh": "", "lang": None}
        self.last_activity = time.time()
        with self.lock:
            self.recent.append(entry)
            del self.recent[:-40]
        bus.publish({"type": "utterance", "uid": uid, "spk": SELF, "name": config.get("self_name") or "", "named": True,
                     "lang": "", "off": round(offset, 2), "pending_tr": bool(self.llm.available and self.cur_translate),
                     "ts": datetime.datetime.fromtimestamp(ts).strftime("%H:%M:%S"), "text": text})
        self.rules.note_self_spoke()
        if self.llm.available:
            self.translate_q.put((mid, uid, entry, None))
        bus.publish({"type": "debug", "kind": "utt", "at": ts, "uid": uid, "by": config.get("self_name") or "Me", "text": text[-80:],
                     "name": False, "fuzzy": "", "q": False, "kw": [], "problem": False, "invite": False}, store=False)
        return uid

    WIN_GAP = 2.5
    WIN_MAX_SEG = 5
    WIN_MAX_CHARS = 160

    def _window_text(self, spk, uid, offset, dur, text):
        w = self.win.get(spk) or []
        if w and offset - w[-1][1] > self.WIN_GAP:
            w = []
        w.append((uid, offset + dur, text))
        w = w[-self.WIN_MAX_SEG:]
        self.win[spk] = w
        for other in list(self.win):
            if other != spk:
                self.win.pop(other, None)
        joined = "".join(t for _, _, t in w) if any("\u3040" <= ch <= "\u9fff" for ch in text) \
            else " ".join(t for _, _, t in w)
        return joined[-self.WIN_MAX_CHARS:]

    def _translate_worker(self):
        recent_pairs = []
        last_mid = None
        while True:
            mid, uid, entry, lang = self.translate_q.get()
            if mid != self.meeting_id and mid not in self.archiving_ids:
                continue
            self.llm.set_meeting_ctx(mid)
            if mid != last_mid:
                recent_pairs.clear()
                last_mid = mid
            if lang == config.get("out_lang") or not self.cur_translate:
                zh = ""
            else:
                ctx = ""
                if recent_pairs:
                    ctx = "(Previous context for reference only; do not translate:\n" + "\n".join(
                        f"{a} => {b}" for a, b in recent_pairs[-4:]) + ")\n\n"
                try:
                    from .context import glossary as _gl
                    terms = ", ".join((_gl.load() + self.meeting_terms)[:45])
                    gl_part = f"(Glossary: {terms})\n" if terms else ""
                    data = self.llm.chat_json(
                        localization.localized_prompt("translation", TRANSLATE_SYS_TMPL, out=tr_name()),
                        f"{gl_part}{ctx}Current utterance: {entry['text']}", max_tokens=900, timeout=20.0, role="translation")
                    data = answers.mapping(data, "translation")
                    zh = answers.text(data, "out").strip()
                    fixed = answers.text(data, "src").strip()
                    if zh.strip() == entry["text"].strip():
                        zh = ""
                    if entry.get("spk") != SELF and fix_ok(entry["text"], fixed):
                        meetings.edit_utterance(uid, text=fixed)
                        entry["text"] = fixed
                        if mid == self.meeting_id:
                            bus.publish({"type": "revise",
                                         "fixes": [{"uid": uid, "text": fixed, "translation": zh}]})
                    recent_pairs.append((entry["text"], zh))
                    del recent_pairs[:-8]
                except Exception as e:
                    log.warning("translate failed for #%s: %s", uid, describe(e))
                    zh = ""
                    if isinstance(e, LLMUnavailable) and str(e) == "out_of_room":
                        self._tell_translation_missed(mid)
            entry["zh"] = zh
            if zh:
                db.execute("UPDATE utterances SET translation=? WHERE id=?", (zh, uid))
            if mid == self.meeting_id and not entry.get("retrans"):
                with self.lock:
                    self.topic_buffer.append(entry)
                    self.last_utt_time = time.time()
                bus.publish({"type": "translation", "uid": uid, "text": zh})

    ENGINE_STALE_SEC = 30.0

    def _engine_worker(self):
        while True:
            mid, uid, text, spk, why, t_q = self.engine_q.get()
            pre = why in ("name", "user_rule")
            if mid != self.meeting_id:
                if pre:
                    bus.publish({"type": "intervention_cancel", "uid": uid, "reason": "none"}, store=False)
                continue
            self.llm.set_meeting_ctx(mid)
            if not pre and time.time() - t_q > self.ENGINE_STALE_SEC:
                log.info("stale candidate dropped (lane=%s, queued %.0fs)", why, time.time() - t_q)
                self._tell_alert_missed(mid)
                continue
            try:
                tail = [f"#{e['uid']} {self.disp(e['spk'])}: {e['text']}"
                        for e in self.recent[-25:]]
                topics_tail = [f"{t['title']}: {_pts_line(json.loads(t['points']))}"
                               for t in db.query(
                                   "SELECT title, points FROM topics WHERE meeting_id=? ORDER BY id DESC LIMIT 2",
                                   (mid,))]
                ev = self.reasoning.evaluate(mid, uid, text, spk, tail, topics_tail,
                                             rules=self.meeting_rules, lane=why)
                if ev:
                    if ev.get("kind") == "CONTRIBUTE":
                        self.last_contrib_shown = time.time()
                    threading.Thread(target=self._expand_stances, args=(mid, ev["iv_id"], uid), daemon=True).start()
                if pre and not ev:
                    bus.publish({"type": "intervention_cancel", "uid": uid, "reason": "none"}, store=False)
            except Exception as e:
                log.error("engine failed (lane=%s): %s", why, describe(e))
                # A fault of the program is not to be reported as a slow model.
                reason = "error" if isinstance(e, LLMUnavailable) else "internal"
                if pre:  # the card says which failure it was
                    on_card = "out_of_room" if reason == "error" and str(e) == "out_of_room" else reason
                    bus.publish({"type": "intervention_cancel", "uid": uid, "reason": on_card}, store=False)
                # Also for a name call: a newer card may already have taken the place of its card.
                self._tell_alert_missed(mid, reason, str(e) if reason == "error" else "")

    def _tell_alert_missed(self, mid, reason="error", code="timeout"):
        """Once per meeting and cause: an alert may be missing."""
        think_less = code in SLOW_ANSWER and self.llm.can_think_less
        with self.lock:
            if mid != self.meeting_id or (mid, reason, think_less) in self.alert_missed_told:
                return
            self.alert_missed_told.add((mid, reason, think_less))
        bus.publish({"type": "alert_missed", "reason": reason, "think_less": think_less})

    def _tell_translation_missed(self, mid):
        """Once per meeting: a translation is missing because thinking used up the room."""
        with self.lock:
            if mid != self.meeting_id or (mid, "translation") in self.alert_missed_told:
                return
            self.alert_missed_told.add((mid, "translation"))
        bus.publish({"type": "translation_missed"})

    def _expand_stances(self, mid, iv_id, uid):
        # A reply that has not come at the time limit is said not to have come, even
        # while a second attempt is still running. One that does arrive replaces that.
        limit = threading.Timer(self.reasoning.stance_limits()[1], self._give_up_on_stances, (iv_id, uid))
        limit.daemon = True
        limit.start()
        replies, reason = None, ""
        try:
            replies = self.reasoning.expand_stances(iv_id)
            if replies and mid == self.meeting_id:
                self.reasoning.publish_replies(iv_id, uid)
        except Exception as e:
            log.warning("expand stances failed for #%s: %s", iv_id, describe(e))
            reason = "out_of_room" if isinstance(e, LLMUnavailable) and str(e) == "out_of_room" else ""
        finally:
            limit.cancel()
            self._give_up_on_stances(iv_id, uid, reason)
        try:
            if replies:
                self.reasoning.complete_meanings(iv_id, uid)
        except Exception as e:
            log.warning("expand stances failed for #%s: %s", iv_id, describe(e))

    def _give_up_on_stances(self, iv_id, uid, reason=""):
        try:
            self.reasoning.give_up_on_stances(iv_id, uid, reason)
        except Exception:
            log.exception("could not note the missing replies of #%s", iv_id)

    def _summary_worker(self):
        while True:
            time.sleep(4)
            if self.state == "idle" or not self.llm.available:
                continue
            with self.lock:
                if not self.topic_buffer:
                    continue
                chars = sum(len(e["text"]) for e in self.topic_buffer)
                idle = time.time() - self.last_utt_time if self.last_utt_time else 0
                due = (idle > float(config.get("topic_pause_sec")) and len(self.topic_buffer) >= 2) \
                    or chars > int(config.get("topic_max_chars"))
                if not due:
                    continue
                buf, self.topic_buffer = self.topic_buffer, []
                mid = self.meeting_id
            if mid:
                try:
                    self._summarize(mid, buf)
                except Exception:
                    log.exception("summary failed")

    def _summarize(self, mid, buf, brief=None, last_topic=None):
        brief = self.cur_brief if brief is None else brief
        last_topic = self.last_topic if last_topic is None else last_topic
        lines = "\n".join(
            f"#{e['uid']} [{datetime.datetime.fromtimestamp(e['ts']):%H:%M:%S}] "
            f"{self.disp(e['spk'], mid)}: {e['text']}" for e in buf)
        prev = ""
        valid_uids = {e["uid"] for e in buf}
        if brief:
            prev += f"=== Meeting brief (provided by user) ===\n{brief[:500]}\n\n"
        if last_topic:
            row = db.query_one("SELECT title, points FROM topics WHERE id=?", (last_topic,))
            if row:
                prev_pts = json.loads(row["points"] or "[]")
                valid_uids |= {p["uid"] for p in prev_pts if isinstance(p, dict) and p.get("uid")}
                prev += f"=== Previous topic ===\n{row['title']}: {_pts_line(prev_pts, with_uid=True)}\n\n"
        if any(e.get("spk") == UNSURE for e in buf):
            lines += "\n\n" + self._unsure_note()
        data = self.llm.chat_json(localization.localized_prompt("summary", SUMMARY_SYS_TMPL, out=out_name(), src=self.src_lang_name(mid)), prev + lines, max_tokens=2500, role="summary")
        data = answers.mapping(data, "topic")
        if not data:
            return
        title = _clean_title(answers.text(data, "title"))
        title_src = answers.text(data, "title_src").strip()
        if title_src == title:
            title_src = ""
        points = _norm_points(data, valid_uids)
        merge = str(data.get("merge_with_prev")).lower() == "true" and last_topic
        if merge:
            tid = last_topic
            db.execute("UPDATE topics SET title=?, title_src=?, points=?, end_ts=? WHERE id=?",
                       (title, title_src, db.to_json(points), buf[-1]["ts"], tid))
            row = db.query_one("SELECT start_ts FROM topics WHERE id=?", (tid,))
            start_ts = (row or {}).get("start_ts") or buf[0]["ts"]
        else:
            tid = db.insert("topics", {"meeting_id": mid, "start_ts": buf[0]["ts"],
                                       "end_ts": buf[-1]["ts"],
                                       "title": title, "title_src": title_src, "points": db.to_json(points)})
            start_ts = buf[0]["ts"]
        if mid == self.meeting_id:
            self.last_topic = tid
        s = datetime.datetime.fromtimestamp(start_ts)
        e = datetime.datetime.fromtimestamp(buf[-1]["ts"])
        if mid == self.meeting_id:
            bus.publish({"type": "topic", "topic_id": tid, "merged": bool(merge),
                         "range": f"{s:%H:%M}~{e:%H:%M}", "title": title, "title_src": title_src, "points": points})
        by_uid = {x["uid"]: x for x in buf}
        for nid in answers.listed(data, "noise")[:5]:
            try:
                nid = int(nid)
                ent = by_uid.get(nid)
                if not ent or ent.get("spk") == SELF:
                    continue
                plain = re.sub(r"[\s、。，,.!?！？~ー〜…・]", "", ent["text"] or "")
                if len(plain) > NOISE_MAX_CHARS or not (_STOCK_RE.match(plain) or _GREETING_RE.match(plain) or len(plain) <= 4):
                    continue
                if not db.query_one("SELECT 1 x FROM utterances WHERE id=?", (nid,)):
                    continue
                db.execute("DELETE FROM utterances WHERE id=?", (nid,))
                meetings.drop_empty_anon_label(mid, ent.get("spk"), store=self.speakers)
                bus.publish({"type": "utterance_delete", "uid": nid})
                log.info("noise utterance #%s removed by context check (%d chars)", nid, len(ent["text"] or ""))
            except Exception:
                continue
        applied = []
        for f in answers.entries(data, "fixes"):
            try:
                f = answers.mapping(f, "fixes[]")
                uid = int(f.get("id"))
                text = answers.text(f, "text").strip()
                ent = by_uid.get(uid)
                if not ent or ent.get("spk") == SELF or not fix_ok(ent["text"], text):
                    continue
                meetings.edit_utterance(uid, text=text)
                ent["text"] = text
                applied.append({"uid": uid, "text": text, "translation": ent["zh"]})
                if self.cur_translate and self.llm.available:
                    self.translate_q.put((mid, uid, {**ent, "retrans": True}, ent.get("lang")))
            except Exception:
                continue
        if applied and mid == self.meeting_id:
            bus.publish({"type": "revise", "fixes": applied})


pipeline = Pipeline()
