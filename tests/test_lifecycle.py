"""What Deban does when the plugin goes quiet, when it leaves, the plugin's "quit",
and the speech model that waits for a click.

Time, the computer's idle time and the words to the Mac app are stood in for;
the requests are real signed ones to the real service (see test_connector.py).
"""
import unittest

from test_connector import Case

SETUP = r"""
class T:
    now, wall, idle = 1000.0, 5_000_000.0, 0.0
life = it.lifecycle
life.start = lambda: None            # ticked by hand here
life.clock, life.idle = lambda: T.now, lambda: T.idle
told = []
it._tell = told.append               # what the Mac app would be told

def later(seconds, heard=False, step=2):
    # The watch looks every `step` seconds; `heard`: the plugin asks every 30 s meanwhile.
    passed, since = 0, 0
    while passed < seconds:
        d = min(step, seconds - passed)
        T.now += d; T.wall += d; passed += d; since += d
        if heard and since >= 30:
            life.heard(); since = 0
        life.tick()

def asleep(hours):
    # The wall clock goes on; the awake clock does not.
    T.wall += hours * 3600
    later(2)

def leaving():
    return [w for w in told if w in ("gone", "quit")]

def plugin_meeting():
    who = pair()
    uuid = start(who)
    say(uuid, "a line")
    told.clear()
    life.heard(); life.tick()
    return who, uuid

def own_meeting():
    assert window.post("/api/meeting/start", json={"consent": True}).json()["meeting_id"]
    told.clear()

def meeting_of_no_plugin():
    # Running, and not the plugin's; not begun through the window, which would make Deban the person's.
    assert server.meeting_start(server.StartIn(consent=True))["meeting_id"]
    told.clear()

def seen():
    s = state()
    return s.get("away"), s.get("still")
"""


class LeaveCase(Case):
    def run_life(self, code):
        return self.run_app(SETUP + code)


class LeavingTests(LeaveCase):
    def test_leaves_three_minutes_after_the_plugin_stops_asking_and_not_before(self):
        out = self.run_life("""
life.for_plugin = True
pair(); life.tick()
later(600, heard=True); connected = leaving()[:]
later(178); early = leaving()[:]
later(4)                                  # Orca quit, or the plugin turned off
print(json.dumps([connected, early, leaving()]))
""")
        self.assertEqual(out, [[], [], ["gone"]])

    def test_the_plugins_own_signed_requests_are_what_counts(self):
        out = self.run_life("""
life.for_plugin = True
who = pair(); life.tick()
for _ in range(20):
    later(30); ask(who, "GET", "/v1/status")   # ten minutes of an idle plugin
while_asking = leaving()[:]
for _ in range(10):
    later(30); raw("GET", "/v1/hello")          # anything on this computer can say hello
print(json.dumps([while_asking, sorted(set(leaving()))]))   # said again while the app stays
""")
        self.assertEqual(out, [[], ["gone"]])

    def test_an_update_of_the_plugin_or_a_short_break_counts_for_nothing(self):
        out = self.run_life("""
life.for_plugin = True
pair(); life.tick()
later(8); life.heard()                     # the plugin restarted after an update
for _ in range(5):
    later(170); life.heard()               # away nearly long enough, and back: from nothing again
print(json.dumps(leaving()))
""")
        self.assertEqual(out, [])

    def test_a_sleeping_computer_is_not_the_plugin_gone(self):
        out = self.run_life("""
life.for_plugin = True
pair(); life.tick()
asleep(8); later(60)
print(json.dumps(leaving()))
""")
        self.assertEqual(out, [])
        # What makes that so for real: the clock the watch reads does not run while the Mac sleeps.
        real = self.run_life("""
from app.lifecycle import Lifecycle
print(json.dumps([Lifecycle(it).clock is time.monotonic, time.get_clock_info("monotonic").implementation, sys.platform]))
""")
        self.assertTrue(real[0])
        if real[2] == "darwin":
            self.assertIn("mach_absolute_time", real[1])

    def test_only_a_deban_the_plugin_started_and_the_person_never_opened(self):
        out = self.run_life("""
pair(); life.tick()
later(1000); theirs = leaving()[:]        # the person started it
life.for_plugin = True
life.person_opened()                       # opened from the Dock in between
later(1000)
print(json.dumps([theirs, leaving(), life.quittable()]))
""")
        self.assertEqual(out, [[], [], False])

    def test_stays_while_anything_is_going_on(self):
        out = self.run_life("""
life.for_plugin = True
pair(); life.tick()
results = {}
def held(name, begin, end):
    told.clear(); life.said_leave = None
    begin(); later(400); results[name] = [leaving()[:]]
    end(); later(40); results[name].append(bool(leaving()))
held("own meeting", meeting_of_no_plugin, lambda: (window.post("/api/meeting/end"), time.sleep(.3), pipeline.archiving_ids.clear()))
held("finishing", lambda: pipeline.archiving_ids.add(99), pipeline.archiving_ids.clear)
held("judging", lambda: it.watching.add("x"), it.watching.clear)
held("model", lambda: pipeline._model_lock.acquire(), lambda: pipeline._model_lock.release())
held("tidying", lambda: setattr(pipeline, "tidying", True), lambda: setattr(pipeline, "tidying", False))
held("upgrading", lambda: setattr(pipeline, "upgrading_since", 1.0), lambda: setattr(pipeline, "upgrading_since", None))
held("starting", lambda: setattr(pipeline, "ready", False), lambda: setattr(pipeline, "ready", True))
print(json.dumps(results))
""")
        self.assertEqual(out, {name: [[], True] for name in
                               ("own meeting", "finishing", "judging", "model", "tidying", "upgrading", "starting")})

    def test_stays_while_a_question_waits_in_the_window(self):
        out = self.run_life("""
life.for_plugin = True
it.open(); life.heard()
begin_pairing(); life.tick()
T.now += 500; T.wall += 500; life.tick()
while_pairing = leaving()[:]
window.post("/api/connector/pair/%s/deny" % state()["pair"]["id"]); window.post("/api/connector/ask-again")
who = pair(); told.clear()
ask_start(who); life.tick()
T.now += 500; T.wall += 500; life.tick()
while_start = leaving()[:]
it.request["expires"] = time.time() - 1     # it runs out unanswered
later(4)
print(json.dumps([while_pairing, while_start, leaving()]))
""")
        self.assertEqual(out, [[], [], ["gone"]])


class MeetingLeftBehindTests(LeaveCase):
    def test_after_a_minute_the_window_says_so_once_and_recording_goes_on(self):
        out = self.run_life("""
life.for_plugin = True
who, uuid = plugin_meeting()
later(600, heard=True); connected = [told[:], seen()]
later(58); early = told[:]
later(4); first = [told[:], seen()]
later(600); again = told[:]
T.idle = 0
print(json.dumps([connected, early, first[0], first[1][0]["paused"], again, pipeline.state, leaving()]))
""")
        self.assertEqual(out, [[[], [None, None]], [], ["show"], False, ["show"], "recording", []])

    def test_the_plugin_coming_back_takes_the_notice_away_and_the_next_break_says_it_again(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
later(70); first = seen()[0]["id"]
ask(who, "GET", "/v1/status"); later(2); back = seen()[0]
later(70); second = seen()[0]["id"]
print(json.dumps([back, first != second, told]))
""")
        self.assertEqual(out, [None, True, ["show", "putaway", "show"]])  # the window goes with the notice

    def test_a_paused_meeting_is_said_to_be_paused_and_stays(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
ask(who, "POST", f"/v1/meeting/{uuid}/pause", {})
later(70)
print(json.dumps([seen()[0]["paused"], pipeline.state]))
""")
        self.assertEqual(out, [True, "paused"])

    def test_the_persons_own_meeting_and_a_disconnect_in_deban_bring_nothing_up(self):
        out = self.run_life("""
T.idle = 100000
pair(); own_meeting(); later(5 * 3600, step=30); own = [told[:], seen()]
window.post("/api/meeting/end"); time.sleep(.3)
window.post("/api/connector/disconnect"); window.post("/api/connector/ask-again")
who, uuid = plugin_meeting()
window.post("/api/connector/disconnect"); told.clear()
later(70)
print(json.dumps([own, told, seen(), pipeline.state]))
""")
        self.assertEqual(out, [[[], [None, None]], [], [None, None], "recording"])

    def test_it_can_be_seen_and_put_away_or_ended_there(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
later(70)
window.post("/api/connector/away-seen"); put_away = [seen()[0], pipeline.state]
ask(who, "GET", "/v1/status"); later(2); later(70)
window.post("/api/meeting/end")
at_once = seen()                     # before the watch has looked again: the card must not come back
later(2)
print(json.dumps([put_away, at_once, seen(), settled(who, uuid)["state"]]))
""")
        self.assertEqual(out, [[None, "recording"], [None, None], [None, None], "final"])


class CalledWindowTests(LeaveCase):
    """A window Deban brought up by itself is put away once nothing is wanted in it."""

    def test_lost_sound_brings_it_its_return_puts_it_away_and_another_loss_brings_it_again(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
def word(w):
    pipeline.sound_note(pipeline.meeting_id, w); return told[:]
steps = [word("computer-ok"), word("computer-lost"), word("computer-stuck"), word("mic-missing")]
steps += [word("mic-ok")]                                    # the computer's sound is still missing
steps += [word("computer-ok"), word("computer-ok"), word("computer-denied")]
later(10); steps.append(told[:])
print(json.dumps(steps))
""")
        self.assertEqual(out, [[], ["show"], ["show"], ["show"], ["show"], ["show", "putaway"], ["show", "putaway"],
                               ["show", "putaway", "show"], ["show", "putaway", "show"]])

    def test_the_meeting_ending_puts_it_away_as_soon_as_it_is_seen_to_for_every_reason_it_came(self):
        out = self.run_life("""
out = {}
for word in ("computer-waiting", "computer-unsure", "computer-lost", "computer-stuck", "mic-missing"):
    if not out:
        who, uuid = plugin_meeting()
    else:
        uuid = start(who); told.clear()
    pipeline.sound_note(pipeline.meeting_id, word)
    window.post("/api/meeting/end")
    settled(who, uuid); time.sleep(.2)
    out[word] = [w for w in told if w in ("show", "putaway")]      # no watch has looked yet
uuid = start(who); told.clear(); life.heard(); life.tick()
later(70); window.post("/api/meeting/end"); settled(who, uuid); time.sleep(.2)
out["the plugin gone"] = [w for w in told if w in ("show", "putaway")]
print(json.dumps(out))
""")
        self.assertEqual(set(out), {"computer-waiting", "computer-unsure", "computer-lost", "computer-stuck",
                                    "mic-missing", "the plugin gone"})
        for name, words in out.items():
            self.assertEqual(words, ["show", "putaway"], f"{name}: {out}")

    def test_it_stays_while_something_is_still_wanted_of_the_person(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
pipeline.sound_note(pipeline.meeting_id, "computer-lost")
pipeline.unsaved_recording = {"meeting_id": 1, "warning": "not_recorded", "partial": True}
window.post("/api/meeting/end"); settled(who, uuid); time.sleep(.2); later(10); warned = told[:]
pipeline.unsaved_recording = None; later(2); seen_it = told[:]
T.idle = 100000
uuid = start(who); told.clear(); life.heard(); later(3 * 3600 + 700, step=30)     # asked, unanswered, ended
ended = [w for w in told if w == "putaway"], state()["notice"]
print(json.dumps([[w for w in warned if w in ("show", "putaway")], [w for w in seen_it if w in ("show", "putaway")], ended]))
""")
        self.assertEqual(out, [["show"], ["show", "putaway"], [[], "unattended_ended"]])

    def test_lines_the_database_will_not_take_bring_the_window_once_and_written_put_it_away(self):
        out = self.run_life("""
life.for_plugin = True
who, uuid = plugin_meeting()
mid = pipeline.meeting_id
pipeline.unsaved.append({"row": {"meeting_id": mid}})          # no worker here tries it again
window.post("/api/meeting/end"); settled(who, uuid); told.clear()
def shown():
    return [w for w in told if w in ("show", "putaway")]
later(20, heard=True); early = shown()
later(20, heard=True); first = shown()
later(300, heard=True); once = shown()
view = ask(who, "GET", f"/v1/meeting/{uuid}")[1]
pipeline.unsaved.clear(); settled(who, uuid); time.sleep(.2); later(2)
print(json.dumps([early, first, once, view["unsaved_lines"], view["complete"], shown(), leaving()]))
""")
        self.assertEqual(out, [[], ["show"], ["show"], 1, False, ["show", "putaway"], []])

    def test_a_meeting_of_the_persons_own_is_left_alone(self):
        out = self.run_life("""
pair(); own_meeting()
pipeline.sound_note(pipeline.meeting_id, "computer-lost"); pipeline.sound_note(pipeline.meeting_id, "computer-ok")
later(10); window.post("/api/meeting/end"); later(2)
print(json.dumps([w for w in told if w in ("show", "putaway")]))
""")
        self.assertEqual(out, [])


class TwoThingsAtOnceTests(LeaveCase):
    """What the recording work and the leaving work each do, happening together."""

    def test_the_plugin_gone_while_the_computers_sound_is_missing(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
def shown():
    return [w for w in told if w in ("show", "putaway")]
pipeline.sound_note(pipeline.meeting_id, "computer-lost")
later(70); gone = [shown(), bool(seen()[0])]
ask(who, "GET", "/v1/status"); later(4); back = [shown(), seen()[0]]      # still missing: the window stays
pipeline.sound_note(pipeline.meeting_id, "computer-ok"); heard = shown()
view = ask(who, "GET", f"/v1/meeting/{uuid}")[1]
print(json.dumps([gone, back, heard, view["missing_audio"], view["state"]]))
""")
        self.assertEqual(out, [[["show", "show"], True], [["show", "show"], None], ["show", "show", "putaway"],
                               ["computer"], "recording"])

    def test_left_running_and_ended_while_the_computers_sound_is_being_taken_up_again(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
T.idle = 100000
pipeline.sound_note(pipeline.meeting_id, "computer-lost")          # the devices are being opened again
later(3 * 3600 + 2, step=30); asked = bool(seen()[1])
told.clear(); later(620, step=4)
view = settled(who, uuid)
late = pipeline.sound_note(None, "computer-ok")                    # the capture's word comes after the end
later(10)
print(json.dumps([asked, pipeline.state, view["state"], view["reason"], view["missing_audio"], state()["notice"],
                  "putaway" in told]))
""")
        self.assertEqual(out, [True, "idle", "incomplete", "no_computer_sound", ["computer"], "unattended_ended", False])

    def test_quit_with_a_gap_still_being_noted(self):
        out = self.run_life("""
life.for_plugin = True
who, uuid = plugin_meeting()
pipeline.sound_note(pipeline.meeting_id, "computer-gap")
it.watching.add("not noted yet")                                    # how a meeting ended is not written down yet
ask(who, "POST", "/v1/quit", {}); settled(who, uuid)
later(60); held = leaving()[:]
it.watching.discard("not noted yet"); later(30)
view = ask(who, "GET", f"/v1/meeting/{uuid}")[1]
print(json.dumps([held, leaving()[:1], view["state"], view["reason"], view["missing_audio"]]))
""")
        self.assertEqual(out, [[], ["quit"], "incomplete", "no_computer_sound", ["computer"]])

    def test_a_start_that_failed_and_a_meeting_that_lacks_sound(self):
        out = self.run_life("""
life.for_plugin = True
who, uuid = plugin_meeting()
pipeline.sound_note(pipeline.meeting_id, "computer-denied")
window.post("/api/meeting/end"); settled(who, uuid); later(4); told.clear()
pipeline.boot_error, pipeline.ready = {"code": "unknown"}, False
later(10, heard=True)
status = ask(who, "GET", "/v1/status")[1]
view = ask(who, "GET", f"/v1/meeting/{uuid}")[1]
later(600)                                                         # the plugin gone: the window holds Deban
print(json.dumps([[w for w in told if w in ("show", "hide", "putaway")], status["start_failed"],
                  status["models"].get("reason", "-"), view["missing_audio"], view["reason"]]))
""")
        self.assertEqual(out, [["show"], True, "-", ["computer"], "no_computer_sound"])


class FirstUseWordTests(LeaveCase):
    def test_the_app_is_told_when_there_is_no_first_use_on_record(self):
        out = self.run_life("""
it.close()
def said():
    told.clear(); it.start_if_wanted(background=True); words = told[:]; it.close(); return words
config.update({"desktop_onboarded": False}); cleared = said()
config.update({"desktop_onboarded": True}); finished = said()
config.update({"desktop_onboarded": False}); told.clear(); it.start_if_wanted(background=False)
print(json.dumps([cleared, finished, told]))
""")
        self.assertEqual(out, [["setup-needed"], [], []])


class LinesWrittenLaterTests(LeaveCase):
    """Lines the database would not take for a while, and took in the end."""

    REFUSING = r"""
import sqlite3
refuse = [False]                                   # from when a meeting is under way
real = db.insert
def insert(table, row):
    if table == "utterances" and refuse[0]:
        raise sqlite3.OperationalError("database is locked")
    return real(table, row)
db.insert = insert
pipeline.SAVE_BEFORE_SUMMARY_SEC = 0.2
def spoken(mid, text):
    pipeline._keep_line({"row": {"meeting_id": mid, "speaker_id": 0, "start_time": 1.0, "end_time": 2.0,
                                 "ts": time.time(), "lang": "ja", "text": text},
                         "emb": None, "dur": 1.0, "newcomer": False, "temp": None, "since": time.monotonic()})
def ended(who, uuid):
    window.post("/api/meeting/end")
    return settled(who, uuid)
def told_of(view):
    return [view["state"], view["complete"], view["reason"], view["unsaved_lines"], view["line_count"]]
"""

    def test_it_is_whole_once_every_line_is_written_and_not_before(self):
        out = self.run_life(self.REFUSING + """
who, uuid = plugin_meeting()
mid = pipeline.meeting_id
refuse[0] = True
spoken(mid, "one"); spoken(mid, "two")
waiting = told_of(ended(who, uuid))
pipeline._save_unsaved(); still = told_of(settled(who, uuid))
refuse[0] = False
pipeline._save_unsaved()
noted = store.verdict(uuid)                       # without anybody asking
print(json.dumps([waiting, still, noted["complete"], told_of(settled(who, uuid))]))
""")
        self.assertEqual(out, [["incomplete", False, "error", 2, 1], ["incomplete", False, "error", 2, 1], True,
                               ["final", True, None, 0, 3]])

    def test_a_line_that_was_never_written_keeps_it_incomplete_and_other_reasons_stay(self):
        out = self.run_life(self.REFUSING + """
who, uuid = plugin_meeting()
mid = pipeline.meeting_id
refuse[0] = True
spoken(mid, "one")
pipeline.lines_dropped.add(mid)                      # another was never made into a line
ended(who, uuid); refuse[0] = False; pipeline._save_unsaved()
lost = told_of(settled(who, uuid))
uuid = start(who)
mid = pipeline.meeting_id
pipeline.sound_note(mid, "computer-lost")
refuse[0] = True
spoken(mid, "one")
ended(who, uuid); refuse[0] = False; pipeline._save_unsaved()
gap = told_of(settled(who, uuid))[:4]
refuse[0] = False
uuid = start(who)
mid = pipeline.meeting_id
refuse[0] = True
spoken(mid, "heard twice")
ended(who, uuid)
pipeline.unsaved.clear()                          # taken out of the queue unwritten, as an echo is
print(json.dumps([lost[:3], gap, told_of(settled(who, uuid))[:2]]))
""")
        self.assertEqual(out, [["incomplete", False, "error"], ["incomplete", False, "no_computer_sound", 0],
                               ["final", True]])


class UnattendedTests(LeaveCase):
    def test_three_hours_recorded_and_an_hour_untouched_are_both_needed(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
T.idle = 3599
later(4 * 3600, step=30); busy = seen()[1]
T.idle = 3600
later(30)
print(json.dumps([busy, bool(seen()[1]), seen()[0], told, pipeline.state]))
""")
        self.assertEqual(out[:3], [None, True, None])
        self.assertEqual(out[3][:2], ["show", "show"])
        self.assertTrue(out[3][2].startswith("ask-"), out[3])
        self.assertEqual(out[4], "recording")

    def test_not_a_moment_before_three_hours_and_paused_time_does_not_count(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
T.idle = 100000
later(3600, step=30)
ask(who, "POST", f"/v1/meeting/{uuid}/pause", {}); life.heard()
later(5 * 3600, step=30)
ask(who, "POST", f"/v1/meeting/{uuid}/resume", {})
later(2 * 3600 - 60, step=30); early = seen()[1]
later(90, step=30)
print(json.dumps([early, bool(seen()[1])]))
""")
        self.assertEqual(out, [None, True])

    def test_sleep_is_not_recording(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
T.idle = 100000
later(600); asleep(10); later(900)
print(json.dumps([seen()[1], pipeline.state]))
""")
        self.assertEqual(out, [None, "recording"])

    def test_never_while_the_plugin_is_there(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
T.idle = 100000
later(6 * 3600, heard=True, step=30)
print(json.dumps([told, seen(), pipeline.state]))
""")
        self.assertEqual(out, [[], [None, None], "recording"])

    def test_no_answer_in_ten_minutes_ends_and_saves_it(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
T.idle = 100000
later(3 * 3600 + 2, step=30)
asked = bool(seen()[1])
later(596); before = pipeline.state
later(8)
view = settled(who, uuid)
out = [asked, before, pipeline.state, view["state"], view["complete"], len(view["lines"]), state()["notice"], seen()]
it.quiet_until = 0
start(who); later(2)                        # the next meeting: the last one's notice is put away
print(json.dumps(out + [state()["notice"]]))
""")
        self.assertEqual(out, [True, "recording", "idle", "final", True, 1, "unattended_ended", [None, None], ""])

    def test_keep_recording_asks_again_only_after_two_hours(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
T.idle = 100000
later(3 * 3600 + 2, step=30)
answered = window.post("/api/connector/still-there").status_code
later(2 * 3600 - 60, step=30); quiet = [seen()[1], pipeline.state]
later(90, step=30)
print(json.dumps([answered, quiet, bool(seen()[1]), pipeline.state, window.post("/api/connector/still-there").status_code]))
""")
        self.assertEqual(out, [200, [None, "recording"], True, "recording", 200])

    def test_the_plugin_coming_back_or_a_pause_in_deban_withdraws_the_question(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
T.idle = 100000
later(3 * 3600 + 2, step=30)
ask(who, "GET", "/v1/status"); later(2); back = seen()[1]
later(900, heard=True); still_on = pipeline.state
later(62); again = bool(seen()[1])
window.post("/api/meeting/pause"); later(2); paused = seen()[1]
later(900)
print(json.dumps([back, still_on, again, paused, pipeline.state]))
""")
        self.assertEqual(out, [None, "recording", True, None, "paused"])

    def test_while_somebody_uses_the_computer_the_question_stays_and_so_does_the_meeting(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
T.idle = 100000
later(3 * 3600 + 2, step=30)
asked = seen()[1]["id"]
T.idle = 30                                   # back at the computer, the card not noticed
later(3600, step=30); in_use = [seen()[1]["id"] == asked, pipeline.state, told.count("show")]
T.idle = 599; later(30); nearly = pipeline.state
T.idle = 600; later(2); left = [pipeline.state, seen(), state()["notice"]]
print(json.dumps([in_use, nearly, left]))
""")
        self.assertEqual(out, [[True, "recording", 4], "recording", ["idle", [None, None], "unattended_ended"]])  # put twice more

    def test_an_untouched_computer_does_not_end_it_before_the_question_is_ten_minutes_old(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
T.idle = 100000
later(3 * 3600 + 2, step=30)
later(590); before = pipeline.state
asleep(9); later(2); after_sleep = pipeline.state   # sleep is not part of the ten minutes
later(20)
print(json.dumps([before, after_sleep, pipeline.state]))
""")
        self.assertEqual(out, ["recording", "recording", "idle"])

    def test_the_computers_idle_time_can_be_read(self):
        out = self.run_life("""
from app.lifecycle import system_idle_seconds
print(json.dumps(system_idle_seconds()))
""")
        self.assertGreaterEqual(out, 0)
        self.assertLess(out, 90 * 86400)


class StartUpFailedTests(LeaveCase):
    def test_the_window_comes_to_say_why_the_plugin_is_told_and_it_goes_once_mended(self):
        out = self.run_life("""
life.for_plugin = True
who = pair(); life.tick(); told.clear()
fine = "start_failed" in ask(who, "GET", "/v1/status")[1]
pipeline.ready, pipeline.boot_error = False, {"code": "backup_failed", "detail": "disk full"}
later(30, heard=True); first = told[:]
later(120, heard=True); again = told[:]
status = ask(who, "GET", "/v1/status")[1]
pipeline.boot_error = None
later(4); trying = told[:]                 # tried again, not up yet: the window stays
pipeline.ready = True
later(4)
print(json.dumps([fine, first, again, status["start_failed"], status["models"]["state"], trying, told]))
""")
        self.assertEqual(out, [False, ["show"], ["show"], True, "failed", ["show"], ["show", "hide"]])

    def test_a_deban_the_person_started_has_its_window_already(self):
        out = self.run_life("""
pair(); life.tick(); told.clear()
pipeline.ready, pipeline.boot_error = False, {"code": "db_error", "detail": "x"}
later(30)
print(json.dumps(told))
""")
        self.assertEqual(out, [])


class CardTests(LeaveCase):
    def test_ok_and_end_meeting_on_a_card_put_the_window_back(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
later(70); told.clear()
window.post("/api/connector/away-seen"); kept = told[:]     # "OK": the window stays, with its End button
told.clear()
ended = window.post("/api/connector/end").status_code
after = told[:]
view = settled(who, uuid)
again = window.post("/api/connector/end").status_code
it.notice = "unattended_ended"; told.clear()
window.post("/api/connector/notice-seen")
print(json.dumps([kept, ended, after, view["state"], again, state()["notice"], told]))
""")
        self.assertEqual(out, [[], 200, ["hide"], "final", 409, "", ["hide"]])

    def test_end_meeting_on_a_card_never_ends_the_persons_own(self):
        out = self.run_life("""
who, uuid = plugin_meeting()
window.post("/api/meeting/end"); time.sleep(.3)
own_meeting()
print(json.dumps([window.post("/api/connector/end").status_code, pipeline.state]))
""")
        self.assertEqual(out, [409, "recording"])

    def test_the_window_of_the_plugins_start_is_let_go_only_once_the_first_use_guide_is_done(self):
        out = self.run_life("""
who = pair()
first = told[:]                             # the guide not yet done: the window stays for it
config.update({"desktop_onboarded": True}); told.clear()
start(who)
told.clear(); it._attention(False); answered = told[:]
told.clear(); it._attention(True)
print(json.dumps([first, answered, told]))
""")
        self.assertEqual(out, [["show", "hide"], ["hide", "setup-done"], ["show"]])


class QuitTests(LeaveCase):
    def test_refused_for_a_deban_that_is_the_persons(self):
        out = self.run_life("""
who = pair()
not_started = ask(who, "POST", "/v1/quit", {})
life.for_plugin = True
quittable = ask(who, "GET", "/v1/status")[1]["quittable"]
own_meeting()
own = ask(who, "POST", "/v1/quit", {})
recording = pipeline.state
window.post("/api/meeting/end"); time.sleep(.3)
life.person_opened()
opened = [ask(who, "POST", "/v1/quit", {}), ask(who, "GET", "/v1/status")[1]["quittable"]]
later(60)
unsigned = raw("POST", "/v1/quit", {})[0]
print(json.dumps([not_started, quittable, own, recording, opened, leaving(), unsigned]))
""")
        self.assertEqual(out, [[409, {"error": "not_yours"}], True, [409, {"error": "in_use"}], "recording",
                               [[409, {"error": "in_use"}], False], [], 401])

    def test_ends_the_meeting_waits_for_it_to_be_saved_then_leaves(self):
        out = self.run_life("""
life.for_plugin = True
who, uuid = plugin_meeting()
window.post("/api/meeting/pause")                  # even one the person paused: the plugin may end it
gate = threading.Event()
write = pipeline._write_recording
def slowly(*a):
    gate.wait(20); return write(*a)
pipeline._write_recording = slowly
answer = ask(who, "POST", "/v1/quit", {})
again = ask(who, "POST", "/v1/quit", {})
later(120, heard=True); finishing = [leaving(), ask(who, "GET", "/v1/meeting/" + uuid)[1]["state"]]
gate.set(); view = settled(who, uuid)
later(8); reading = leaving()[:]
later(6)
print(json.dumps([answer, again, finishing, view["state"], reading, leaving()]))
""")
        self.assertEqual(out, [[200, {"state": "quitting"}], [200, {"state": "quitting"}], [[], "finishing"],
                               "final", [], ["quit"]])

    def test_withdraws_its_own_waiting_question_and_does_not_wait_for_the_model(self):
        out = self.run_life("""
life.for_plugin = True
who = pair(); told.clear()
request = ask_start(who)
pipeline._model_lock.acquire()
answer = ask(who, "POST", "/v1/quit", {})[0]
withdrawn = request_status(who, request)
later(14)
print(json.dumps([answer, withdrawn, state()["start"], leaving()]))
""")
        self.assertEqual(out, [200, "cancelled", None, ["quit"]])

    def test_a_new_start_or_a_meeting_not_the_plugins_takes_it_back(self):
        out = self.run_life("""
life.for_plugin = True
who = pair(); told.clear()
ask(who, "POST", "/v1/quit", {})
ask_start(who); wanted = life.quit_wanted
window.post("/api/connector/start/%s/cancel" % state()["start"]["id"])
it.quiet_until = 0
ask(who, "POST", "/v1/quit", {})
meeting_of_no_plugin(); later(20, heard=True)
window.post("/api/meeting/end"); time.sleep(.5); later(20, heard=True)
it.request = {"id": "0" * 32, "connection": who[0], "status": "starting", "expires": time.time() + 60}
being_made = ask(who, "POST", "/v1/quit", {})
print(json.dumps([wanted, leaving(), being_made]))
""")
        self.assertEqual(out, [False, [], [409, {"error": "not_now"}]])


FAKE_MODELS = r"""
import urllib.request
from app import models
fetched = []
def offline(request, *a, **k):
    fetched.append([request.full_url.split("/resolve/")[0].rsplit("/", 1)[-1], request.headers.get("Range")])
    raise OSError("no network in a test")
models.urllib.request.urlopen = offline
contents = {"config.json": b"c" * 10, "model.bin": b"m" * 100}
models.SHA256[models.WHISPER] = {n: hashlib.sha256(v).hexdigest() for n, v in contents.items()}
models.FILES[models.WHISPER] = tuple(contents)
models.SIZES.clear(); models.SIZES.update({n: len(v) for n, v in contents.items()})
folder = models.local_dir(models.WHISPER)
def warmup():
    models.ensure(models.WHISPER)          # the real fetching; only loading the model is stood in for
    pipeline.asr.engine = object()
pipeline.asr.warmup = warmup
pipeline.asr.engine = None
meeting_pipeline.preload_vad = lambda: None

def quiet():
    for _ in range(400):
        time.sleep(.02)
        if not pipeline._model_lock.locked():
            time.sleep(.05)
            if not pipeline._model_lock.locked():
                return
def status(who):
    return ask(who, "GET", "/v1/status")[1]
"""


class ModelTests(LeaveCase):
    def run_models(self, code):
        return self.run_life(FAKE_MODELS + code)

    def test_a_failure_says_whether_the_download_or_the_loading_failed(self):
        out = self.run_models("""
who = pair()
out = []
def tried():
    pipeline.asr.engine = None
    pipeline.prepare_models(); time.sleep(.2); quiet()
    said = status(who)["models"]
    out.append([said["state"], said.get("reason", "-")])
def cut(url, dest, key=""):
    raise OSError("the connection was lost")
models._fetch = cut
tried()                                                   # not downloaded
folder.mkdir(parents=True, exist_ok=True)
for name, content in contents.items():
    (folder / name).write_bytes(content)
def broken():
    models.ensure(models.WHISPER)
    raise RuntimeError("the model cannot be loaded here")
pipeline.asr.warmup = broken
tried()                                                   # all there; this copy cannot load it
(folder / "model.bin").write_bytes(b"damaged")            # though marked complete before
tried()
out.append((folder / ".complete").exists())               # the mark is off: the next try fetches
pipeline.boot_error = {"code": "unknown"}
out.append(status(who)["models"].get("reason", "-"))
print(json.dumps(out))
""")
        self.assertEqual(out, [["failed", "download"], ["failed", "load"], ["failed", "download"], False, "-"])

    def test_nothing_is_fetched_until_the_click_in_the_plugin(self):
        out = self.run_models("""
pipeline.downloads_held = True
who = pair()
pipeline.prepare_models(); quiet()
waiting = [fetched[:], status(who), window.get("/api/models/status").json()["waiting"]]
answer = ask(who, "POST", "/v1/models/download", {})[0]
time.sleep(.3); quiet()
print(json.dumps([waiting, answer, [f[0] for f in fetched], status(who)["models"]["state"]]))
""")
        (nothing, before, shown), answer, after, state = out
        self.assertEqual(nothing, [])
        self.assertEqual((before["ready"], before["models"]), (False, {"state": "waiting", "done": 0, "total": 110}))
        self.assertTrue(shown)
        self.assertEqual((answer, after, state), (200, ["faster-whisper-small"], "failed"))

    def test_half_fetched_shows_what_is_there_and_goes_on_from_it(self):
        out = self.run_models("""
folder.mkdir(parents=True)
(folder / "config.json").write_bytes(contents["config.json"])
(folder / "model.bin.part").write_bytes(b"m" * 40)
pipeline.downloads_held = True
who = pair()
pipeline.prepare_models(); quiet()
held = [fetched[:], status(who)["models"]]
ask(who, "POST", "/v1/models/download", {}); time.sleep(.3); quiet()
print(json.dumps([held, fetched]))
""")
        self.assertEqual(out, [[[], {"state": "waiting", "done": 50, "total": 110}],
                               [["faster-whisper-small", "bytes=40-"]]])

    def test_progress_while_it_comes(self):
        out = self.run_models("""
gate = threading.Event()
def slowly(url, dest, key=""):
    dest.with_suffix(dest.suffix + ".part").write_bytes(b"c" * 4)
    models._progress(key, done=4, total=10)
    gate.wait(20); raise OSError("stopped")
models._fetch = slowly
pipeline.downloads_held = True
who = pair()
pipeline.prepare_models(); quiet()
ask(who, "POST", "/v1/models/download", {}); time.sleep(.5)
coming = status(who)["models"]
gate.set(); quiet()
print(json.dumps(coming))
""")
        self.assertEqual(out, {"state": "downloading", "done": 4, "total": 110})

    def test_what_is_already_there_is_loaded_without_a_click_and_without_the_network(self):
        out = self.run_models("""
folder.mkdir(parents=True)
for name, content in contents.items():
    (folder / name).write_bytes(content)          # there, but not yet marked by this version
pipeline.downloads_held = True
who = pair()
pipeline.prepare_models(); quiet()
print(json.dumps([fetched, status(who)["models"]["state"], status(who)["ready"]]))
""")
        self.assertEqual(out, [[], "ready", True])

    def test_opening_deban_or_asking_in_its_window_fetches_as_ever(self):
        for release in ("life.person_opened()", "window.post('/api/models/prepare')"):
            out = self.run_models("""
pipeline.downloads_held = True
pipeline.prepare_models(); quiet()
before = len(fetched)
%s; time.sleep(.3); quiet()
print(json.dumps([before, len(fetched), pipeline.downloads_held]))
""" % release)
            self.assertEqual(out, [0, 1, False], release)

    def test_a_click_while_the_held_try_is_still_looking_is_not_lost(self):
        out = self.run_models("""
gate = threading.Event()
look = models.needs_fetch
def slowly(repo):
    gate.wait(20); return look(repo)
models.needs_fetch = slowly
pipeline.downloads_held = True
pipeline.prepare_models()
pipeline.release_downloads()
models.needs_fetch = look
gate.set(); time.sleep(.3); quiet()
print(json.dumps(len(fetched)))
""")
        self.assertEqual(out, 1)

    def test_agreeing_to_speaker_recognition_is_the_click_for_its_model_and_only_for_it(self):
        out = self.run_models("""
pipeline.prepare_models(); quiet()
ordinary = len(fetched)
fetched.clear()
pipeline.downloads_held = True
pipeline.prepare_models(); quiet()
not_agreed = [fetched[:], window.get("/api/consent").json()["voice_model_missing"]]
window.post("/api/consent", json={"voiceprint": False}); time.sleep(.3); quiet()
refused = fetched[:]
window.post("/api/consent", json={"voiceprint": True}); time.sleep(.3); quiet()
print(json.dumps([ordinary, not_agreed, refused, [f[0] for f in fetched], pipeline.downloads_held, pipeline.models_waiting]))
""")
        self.assertEqual(out, [1, [[], True], [], ["spkrec-ecapa-voxceleb"], True, True])  # the other still waits

    def test_the_box_says_nothing_of_a_download_when_the_voice_model_is_there(self):
        out = self.run_models("""
models.needs_fetch = lambda repo: False
print(json.dumps(window.get("/api/consent").json()["voice_model_missing"]))
""")
        self.assertFalse(out)

    def test_the_sizes_said_are_the_models(self):
        import json
        import pathlib
        import tempfile
        from test_data_layer import run
        with tempfile.TemporaryDirectory() as data:  # importing the app looks at its data folder
            sizes, key = run("""
import json
from app import models
print(json.dumps([models.SIZES, f"{models.WHISPER}@{models.REVISIONS[models.WHISPER]}"]))
""", pathlib.Path(data))
        recorded = json.loads((pathlib.Path(__file__).resolve().parents[1] / "scripts/model_sizes.json").read_text())
        self.assertEqual(sizes, recorded[key])


if __name__ == "__main__":
    unittest.main()
