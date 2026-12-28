"""What Deban does when the connected app is no longer there, and when to leave.

The plugin makes a signed request every 30 seconds while it is running. Silence
means Orca was quit or the plugin turned off. (And when a Deban started for the plugin
cannot start up, its window comes: only there does it say why. Not the copy that shows
none.) Then:

(The copy the plugin downloaded shows no window: what a window would have said
is told to the Mac app as a fault, for its menu bar and a quiet notification, and
to the plugin's page. See fault().)

- started by the plugin, nothing going on: the Mac app is told it may leave
  (it stays if the person has opened it, or if a window is up);
- a meeting the plugin started is still running: the window comes up and says so.
  Recording goes on;
- and after hours of that with nobody at the computer, the person is asked
  whether the meeting is still on. With no answer, and the computer untouched all
  that while, it ends, normally: everything recorded until then is kept. While
  somebody is using the computer the question stays and so does the meeting, and
  every half hour the window and the notification put it again.

Time that counts here is time the computer was awake (time.monotonic), so sleep
is neither silence from the plugin nor hours of recording.
"""
import logging
import secrets
import sys
import threading
import time

from . import config, connector_store as store, localization
from .events import bus

log = logging.getLogger("server.lifecycle")

TICK_SECONDS = 2
SAY_AGAIN_SECONDS = 30  # the app may have a window up: told again, not every tick
READ_SECONDS = 10       # after "quit" was asked and all is saved: time to read the result
# Said once something is over: the person can put these aside in the menu bar.
PUT_ASIDE = ("ended", "cut", "lost", "away")
# Of the running meeting: each is told of once in it, however often it goes and comes back.
OF_THE_MEETING = ("room", "lines", "mic", "computer")
# What the Mac app says of the microphone where the person has not given it.
MIC_LEFT_OUT = ("denied", "notAsked")


def system_idle_seconds() -> float:
    """How long since anyone touched the keyboard or the mouse. Reading it needs
    no permission. Zero where it cannot be read: nobody is then taken to be away."""
    if sys.platform != "darwin":
        return 0.0
    import ctypes
    graphics = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    since = graphics.CGEventSourceSecondsSinceLastEventType
    since.restype = ctypes.c_double
    since.argtypes = [ctypes.c_int32, ctypes.c_uint32]
    return since(0, 0xFFFFFFFF)  # this login session, any input


class Lifecycle:
    gone_after = 60             # of a running meeting: the window says the plugin has gone
    quit_after = 180            # with nothing going on: leave
    long_after = 3 * 3600       # recorded, before anyone is asked
    idle_after = 3600           # with the computer untouched this long
    answer_within = 600         # and untouched this long after the question, it ends
    ask_again_after = 2 * 3600
    remind_after = 1800         # a question still unanswered is put in front of them again
    unwritten_after = 30        # lines the database has not taken for this long are told of

    def __init__(self, connector):
        self.connector = connector
        self.clock, self.idle = time.monotonic, system_idle_seconds
        self.for_plugin = False  # this run of Deban was started by the plugin
        self.by_person = False   # and the person has since opened it
        self.thread = None
        self.heard_at = None
        self.quit_wanted = False
        self.said_leave = None
        self.said_held = False      # that a recording is waiting to be written, and why Deban stays
        self.ended_off = False      # the meeting ended for want of an answer was no longer being recorded
        self.cut_off = None         # the meeting whose app disconnected itself: left behind at once
        self.failure_shown = False  # the window is up to say why Deban could not start
        self.cut_short = None       # the meeting that was ended because its sound stopped coming
        self.told_fault = None      # (code, which one) the Mac app's menu bar shows
        self.told_in = ""           # and in which language
        self.notified = set()       # faults that have had their notification
        self.last_meeting = None    # the one running, or the last that did
        self.noted_unwritten = None  # which of the marks for "not all written yet" are there
        self.dismissed = set()      # faults the person has put aside in the menu bar
        self.unwritten_since = None  # since when some line could not be written
        self.ready_since = None  # when a quit that was asked for could first happen
        self.meeting = None      # the running one, with what follows about it
        self.recorded = 0.0
        self.away = None         # {"id", "seen"} while the window says the plugin has gone
        self.question = None     # {"id", "since", "put"} while the person is asked
        self.snoozed_until = 0.0
        self._ticked = None
        self._now = 0.0
        self._lock = threading.RLock()

    def heard(self):
        """A request the connected app signed."""
        self.heard_at = self.clock()

    def start(self):
        with self._lock:
            if self.thread:
                return
            self.heard_at = self.heard_at or self.clock()  # it has this long to show up
            self.thread = threading.Thread(target=self._run, daemon=True, name="lifecycle")
        self.thread.start()

    def _run(self):
        while True:
            time.sleep(TICK_SECONDS)
            try:
                self.tick()
            except Exception:  # never a reason to stop watching
                log.exception("the watch over the connected app failed")

    def silent_for(self) -> float:
        return self.clock() - self.heard_at if self.heard_at is not None else 0.0

    def tick(self):
        from .pipeline import pipeline
        with self._lock:
            now = self._now = self.clock()
            before, self._ticked = self._ticked, now
            awake = now - before if before is not None else 0.0
            mid, state = pipeline.meeting_id, pipeline.state
            if mid != self.meeting:
                self.meeting, self.recorded, self.snoozed_until = mid, 0.0, 0.0
                self._clear()
                if mid is not None:
                    self.cut_short, self.last_meeting = None, mid
                    self.notified = {each for each in self.notified if each[0] not in OF_THE_MEETING}
                if mid is not None and self.connector.notice == "unattended_ended":
                    self.connector.notice = ""  # about the last one: the next can be said again
                    self.connector._changed()
            elif state == "recording":
                self.recorded += awake
            self._watch_start_up(pipeline)
            self._watch_meeting(pipeline, mid, state, now)
            self._watch_lines(pipeline, now)
            self._watch_held(pipeline)
            self._watch_fault(pipeline)
            self._mark_unwritten(pipeline)
            self.connector.put_away_if_done()
            self._leave_if_done(pipeline, now)

    # --- Deban could not start up ---

    def _watch_start_up(self, pipeline):
        """Why, and what can be done (try the copy again, open the data folder), is
        said in the window, and the plugin's start keeps that away. The copy that shows no
        window brings none: the app's page, the menu bar and a notification say it, and
        the window comes when the person opens Deban there."""
        if self.for_plugin and pipeline.boot_error and not self.failure_shown:
            self.failure_shown = True
            self.connector._attention(True)
        elif self.failure_shown and pipeline.ready and not pipeline.boot_error:
            self.failure_shown = False  # mended by a press there: out of the way again
            self.connector._attention(False)

    # --- lines that cannot be written ---

    def _watch_lines(self, pipeline, now):
        """The window says so in its own words; a Deban kept in the background would
        otherwise say nothing, and does not leave while they wait."""
        if not pipeline.unsaved:
            self.unwritten_since, self.connector.lines_said = None, False
            return
        if self.unwritten_since is None:
            self.unwritten_since = now
        if self.for_plugin and not self.by_person and not self.connector.lines_said \
                and now - self.unwritten_since >= self.unwritten_after:
            self.connector.say_lines_unwritten()

    # --- a meeting of the plugin's with the plugin gone ---

    def _clear(self):
        """Nothing is said or asked about the meeting any more."""
        if self.away or self.question:
            self.away = self.question = None
            self.connector._changed()

    def _watch_meeting(self, pipeline, mid, state, now):
        # Only a meeting the plugin started: one begun in Deban is the person's.
        cut = mid is not None and mid == self.cut_off
        if mid is None or mid != self.connector.plugin_meeting or state == "idle" \
                or (self.silent_for() < self.gone_after and not cut):
            self._clear()
            return
        # Not said to someone who has just disconnected it here, in Deban, themselves.
        if not self.away and (store.connected() or cut):
            self.away = {"id": secrets.token_hex(8), "seen": False}
            self.connector._changed()
            self.connector._attention(True)
        if self.question:
            if state != "recording":
                self.question = None  # paused by the person: nothing is piling up
                self.connector._changed()
            elif now - self.question["since"] >= self.answer_within and self.idle() >= self.answer_within:
                self._end_unattended(pipeline, mid)
            elif now - self.question["put"] >= self.remind_after:
                self._put_question(now)  # somebody is there and has not seen it, or has closed it
        elif (state == "recording" and self.recorded >= self.long_after and now >= self.snoozed_until
              and self.idle() >= self.idle_after):
            self.question = {"id": secrets.token_hex(8), "since": now}
            log.info("meeting %s: asking whether it is still on", mid)
            self.connector._changed()
            self._put_question(now)

    def _put_question(self, now):
        """The window in front, and a notification beside it."""
        self.question["put"] = now
        self.connector._attention(True)
        from .pipeline import pipeline
        self.connector._tell("ask-" + localization.language() + ("-off" if pipeline.room_stop else ""))

    # --- what a window would have said ---

    def faults(self, pipeline) -> list:
        """(code, which one) of everything a window would be saying. What is wrong now
        comes before what happened."""
        mid = pipeline.meeting_id if pipeline.state != "idle" else None
        sound = pipeline.sound_now
        found = []
        if pipeline.boot_error:
            found.append(("start", ""))
        if mid is not None and pipeline.room_stop:
            found.append(("room", mid))
        if pipeline.unsaved and self.unwritten_since is not None \
                and self._now - self.unwritten_since >= self.unwritten_after:
            found.append(("lines", self.unwritten_since))
        if mid is not None:
            # A microphone the person has not given is their choice, not something gone wrong.
            if sound["microphone"] and self.connector.sound_access["microphone"] not in (*MIC_LEFT_OUT, "asking"):
                found.append(("mic", mid))
            if sound["computer"] in self.connector.SOUND_CALLS:
                found.append(("computer", mid))
        if self.question:
            found.append(("still", self.question["id"]))
        if pipeline.recordings_waiting():
            found.append(("held", ""))
        lost = set(pipeline.recording_notices)
        if pipeline.unsaved_recording:
            lost.add(pipeline.unsaved_recording["meeting_id"])
        if lost:
            found.append(("lost", tuple(sorted(lost))))
        if self.cut_short is not None:
            found.append(("cut", self.cut_short))
        if self.connector.notice == "unattended_ended":
            found.append(("ended", ""))
        if self.away and not self.away["seen"]:
            found.append(("away", self.away["id"]))
        return found

    def _said_as(self, fault) -> set:
        """What a fault is remembered by once it has been told of."""
        code, which = fault
        if code in OF_THE_MEETING:
            return {(code, self.last_meeting)}
        if code == "lost":
            return {(code, each) for each in which}
        return {fault}

    def _watch_fault(self, pipeline):
        """Tells the Mac app: the first thing to say goes on the mark in its menu bar, and
        each new one has a quiet notification, whatever else is already wrong."""
        present = self.faults(pipeline)
        now = set().union(*map(self._said_as, present))
        # Gone and come again is said again; within a meeting, what is of the meeting is not.
        self.notified = {each for each in self.notified if each[0] in OF_THE_MEETING or each in now}
        self.dismissed &= set(present)
        # Recorded again: what goes wrong with the computer's sound after this is news.
        if pipeline.state != "idle" and not pipeline.sound_now["computer"]:
            self.notified = {each for each in self.notified if each[0] != "computer"}
        # A meeting whose sound stopped coming is said by every copy: it ends with nobody there.
        windowless = self.connector.windowless()
        shown = [each for each in present if each not in self.dismissed and (windowless or each[0] == "cut")]
        # The question has its own notification, which is put again while it waits.
        new = [each for each in shown if each[0] != "still" and self._said_as(each) - self.notified]
        for each in new:
            self.notified |= self._said_as(each)
        top = shown[0] if shown else None
        words = []
        language = localization.language()
        if top != self.told_fault or top in new or (top and language != self.told_in):
            words.append("fault-none" if not top else f"{'fault' if top in new else 'mark'}-{top[0]}")
        words += [f"note-{each[0]}" for each in new if each != top]
        if windowless and self._mic_left_out_to_say(pipeline):
            words.append("note-mic")
        self.told_fault, self.told_in = top, language
        for word in words:
            self.connector._tell(word if word == "fault-none" else f"{word}-{language}")
        if words:
            self.connector._changed()

    def _mic_left_out_to_say(self, pipeline) -> bool:
        """A meeting without a microphone the person has not given is said once, not at
        every meeting. Given, and left out again later, it is said once more."""
        access = self.connector.sound_access["microphone"]
        told = bool(config.get("mic_left_told"))
        missing = pipeline.meeting_id is not None and pipeline.state != "idle" and pipeline.sound_now["microphone"]
        say = bool(missing) and access in MIC_LEFT_OUT and not told
        if say or (told and access == "granted"):
            try:
                config.update({"mic_left_told": say})
            except OSError as failed:  # said again another time, then
                log.warning("could not note what was said about the microphone: %s", failed.strerror)
        return say

    # --- for whoever would end the program without its say ---

    def _mark_unwritten(self, pipeline):
        """Two files beside the plugin's copy, for the plugin when nothing answers it.
        "unwritten": something is not yet written (a meeting running, one being
        finished, sound or lines held), so the program is not ended by force.
        "recoverable": none of that is in memory alone, so it may be told to end.
        Without the second it is not told to at all. Both are made while there is
        room, and taking one away works on a full disk too."""
        unwritten = bool(pipeline.state != "idle" or pipeline.archiving_ids or pipeline.recordings_waiting()
                         or pipeline.unsaved or pipeline.only_in_memory())
        marks = (unwritten, unwritten and not pipeline.only_in_memory())
        if marks == self.noted_unwritten or not (self.for_plugin and self.connector.own_copy()):
            return
        folder = self.connector.pair_dir().parent
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if not marks[1]:
                (folder / "recoverable").unlink(missing_ok=True)  # first: never less careful in between
            for name, there in zip(("unwritten", "recoverable"), marks):
                if there:
                    (folder / name).touch(mode=0o600)
                else:
                    (folder / name).unlink(missing_ok=True)
            self.noted_unwritten = marks
        except OSError as failed:
            log.warning("could not mark whether all is written: %s", failed.strerror)

    def fault_seen(self):
        """"OK" beside it in the menu bar."""
        with self._lock:
            found = self.told_fault
            if not found or found[0] not in PUT_ASIDE:
                return
            self.dismissed.add(found)
            if found[0] == "cut":
                self.cut_short = None
            elif found[0] == "ended":
                self.connector.notice = ""
            elif found[0] == "away" and self.away:
                self.away["seen"] = True
        self.connector._changed()

    def _end_unattended(self, pipeline, mid):
        self.question = self.away = None
        self.ended_off = bool(pipeline.room_stop)  # gone once the meeting is: its card says what was kept
        before, self.connector.notice = self.connector.notice, "unattended_ended"  # first: the window stays for it
        if pipeline.end_meeting(expected_mid=mid):
            log.info("meeting %s ended: nobody answered", mid)
        else:
            self.connector.notice = before
        self.connector._changed()

    def still_there(self) -> bool:
        """The person says the meeting is still on."""
        with self._lock:
            if not self.question:
                return False
            self.question = None
            self.snoozed_until = self.clock() + self.ask_again_after
            if self.away:
                self.away["seen"] = True
        self.connector._changed()
        self.connector._attention(False)
        return True

    def away_seen(self) -> bool:
        with self._lock:
            if not self.away:
                return False
            self.away["seen"] = True
        self.connector._changed()
        return True

    def window_state(self) -> dict:
        from .pipeline import pipeline
        # Gone the moment the meeting is, not at the watch's next look.
        running = pipeline.meeting_id == self.meeting and pipeline.state != "idle"
        away, question = (self.away, self.question) if running else (None, None)
        off = bool(pipeline.room_stop)  # not recorded for lack of room: the cards do not say "recording"
        return {
            "still": ({"id": question["id"], "minutes": max(1, round(self.answer_within / 60)), "off": off}
                      if question else None),
            "away": ({"id": away["id"], "paused": pipeline.state == "paused", "off": off}
                     if away and not away["seen"] and not question else None),
            "ended_off": self.ended_off and self.connector.notice == "unattended_ended",
        }

    # --- leaving ---

    def person_opened(self):
        """Opened from the Dock or the Finder: an ordinary Deban from here on."""
        from .pipeline import pipeline
        self.by_person, self.quit_wanted = True, False
        if pipeline.downloads_held:
            pipeline.release_downloads()

    def quittable(self) -> bool:
        return self.for_plugin and not self.by_person

    def _may_leave(self, pipeline, asked_to) -> bool:
        connector = self.connector
        with connector.lock:
            connector._expire()
            asked = connector.waiting or (connector.request and connector.request["status"] in ("waiting", "starting"))
        return not (asked
                    or (not asked_to and self.told_fault)
                    or pipeline.state != "idle" or pipeline.archiving_ids or connector.watching  # recording, finishing
                    # Lines not written yet: quitting now would put up the box about them.
                    or pipeline.unfinished() or pipeline.summarizing
                    # A model half fetched goes on next time: not waited for when asked to quit.
                    or (not asked_to and pipeline._model_lock.locked())
                    or any(t.name == "summary-translate" for t in threading.enumerate())  # a summary's translation
                    or pipeline.tidying or pipeline.upgrading_since
                    or not (pipeline.ready or pipeline.boot_error))                             # still starting

    def _leave_if_done(self, pipeline, now):
        if not self.quittable():
            return
        if self.quit_wanted and pipeline.state != "idle" and pipeline.meeting_id != self.connector.plugin_meeting:
            self.quit_wanted = False  # the person began a meeting of their own meanwhile
        if not (self.quit_wanted or self.silent_for() >= self.quit_after) or not self._may_leave(pipeline, self.quit_wanted):
            self.ready_since = None
            return
        if not self.quit_wanted and pipeline.recordings_waiting():
            # Leaving by itself would lose what is only in memory: the person is told, once.
            self._say_held()
            return
        if self.quit_wanted:
            self.ready_since = now if self.ready_since is None else self.ready_since
            if now - self.ready_since < READ_SECONDS:
                return
        if self.said_leave is None or now - self.said_leave >= SAY_AGAIN_SECONDS:
            self.said_leave = now
            log.info("nothing left to do for the plugin: the app may leave")
            self.connector._tell("quit" if self.quit_wanted else "gone")
            if self.quit_wanted and pipeline.recordings_waiting():
                # The app asks the person, who may keep it open to make room: asked once, or the
                # question would come back every half minute until they gave in.
                self.quit_wanted = False

    def _say_held(self):
        if self.said_held or self.connector.notice:
            return  # said already, or after what is on screen now
        self.said_held = True
        self.connector.notice = "recording_waiting"
        self.connector._attention(True)
        self.connector._changed()

    def _watch_held(self, pipeline):
        """Written meanwhile: what was said about it goes, and the window with it
        unless the person has it."""
        if pipeline.recordings_waiting():
            return
        self.said_held = False
        if self.connector.notice == "recording_waiting":
            self.connector.notice = ""
            self.connector._changed()
            self.connector._tell("putaway")

    def quit_asked(self):
        """The panel's "end the meeting and quit Deban". The recording is saved and
        summed up first; the app is told to leave once that is done."""
        self.quit_wanted, self.said_leave, self.ready_since = True, None, None
        bus.publish({"type": "connector"}, store=False)
