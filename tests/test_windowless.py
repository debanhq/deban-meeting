"""The copy the plugin downloaded shows no window: what would have brought one is
said by the panel, the menu bar and a quiet notification. Only what needs a click
in Deban, and an app installed by hand, still use the window."""
import unittest

from test_connector import Case

SETUP = r"""
from app import connector_store as store, localization
localization.language = lambda: "ja"
told = []
it._tell = told.append                              # what the Mac app would be told
life = it.lifecycle
clock = [1000.0]
life.clock, life.idle = (lambda: clock[0]), (lambda: 0)
def later(seconds):
    for _ in range(int(seconds)):
        clock[0] += 1
        life.tick()
def shows():
    return told.count("show")
def spoken():                                       # words about faults, less their language
    return [w.removesuffix("-ja") for w in told if w.startswith(("fault-", "note-", "mark-"))]
def said(prefix):
    return [w for w in told if w.startswith(prefix)]

def own(value=True):
    door.own_copy = lambda: value
    life.for_plugin, life.by_person = True, False

def recording():
    who = pair(); life.tick()
    status, answer = ask(who, "POST", "/v1/meeting/start", {"consent": True})
    uuid = ask(who, "GET", "/v1/request/" + answer["request"])[1]["meeting"]
    life.tick(); told.clear()
    return who, uuid
"""


class WindowlessTests(Case):
    def run_copy(self, code):
        return self.run_app(SETUP + code)

    def test_sound_missing_brings_no_window(self):
        out = self.run_copy("""
seen = []
for value in (True, False):                          # the plugin's copy, then one installed by hand
    own(value)
    who, uuid = recording()
    mid = pipeline.meeting_id
    pipeline.sound_now.update(computer="denied")
    it.sound_trouble(mid, "computer-denied"); it.sound_trouble(mid, "no-room")
    seen.append(shows() > 0)
    pipeline.sound_now.update(computer="")
    pipeline.end_meeting(); settled(who, uuid); it.disconnect(); store.ask_again(); it.open(); it.quiet_until = 0
print(json.dumps(seen))
""")
        self.assertEqual(out, [False, True])

    def test_the_plugin_gone_is_a_notification_and_the_menu_bar_ends_it(self):
        out = self.run_copy("""
own()
who, uuid = recording()
ask(who, "POST", "/v1/disconnect", {})
told.clear(); life.tick()
first = [shows(), said("fault-"), pipeline.state]
it.end_from_menu()
def stored():
    return db.query_one("SELECT status FROM meetings WHERE uuid=?", (uuid,))["status"]
for _ in range(100):
    if stored() == "done": break
    time.sleep(0.05)
print(json.dumps([first, pipeline.state, stored() == "done"]))
""")
        self.assertEqual(out, [[0, ["fault-away-ja"], "recording"], "idle", True])

    def test_still_there_is_asked_without_a_window_and_answered_from_the_menu_bar(self):
        out = self.run_copy("""
own()
who, uuid = recording()
life.long_after = life.idle_after = 0; life.idle = lambda: 10 ** 6; life.answer_within = 10 ** 7
later(life.gone_after + 4)
asked = [shows(), said("ask-")[:1], said("mark-"), life.question is not None]
it.still_there_from_menu()
print(json.dumps([asked, life.question, pipeline.state]))
""")
        self.assertEqual(out, [[0, ["ask-ja"], ["mark-still-ja"], True], None, "recording"])

    def test_ended_for_want_of_an_answer_and_a_waiting_recording_are_notifications(self):
        out = self.run_copy("""
own()
who, uuid = recording()
life.long_after = life.idle_after = 0; life.idle = lambda: 10 ** 6; life.answer_within = 5
later(life.gone_after + 30)
ended = [shows(), said("fault-"), pipeline.state]
told.clear()
pipeline.recordings_waiting = lambda: 1
life.said_held = False; it.notice = ""
life._say_held(); life.tick()
print(json.dumps([ended, shows(), said("fault-")]))
""")
        self.assertEqual(out, [[0, ["fault-ended-ja"], "idle"], 0, ["fault-held-ja"]])

    def test_what_needs_a_click_still_comes(self):
        out = self.run_copy("""
own()
who = pair(); told.clear()
begin_pairing()                                       # the plugin lost its key: one click to replace
first = shows()
window.post(f"/api/connector/pair/{it.waiting['id']}/deny"); it.quiet_until = 0; told.clear()
ask(who, "POST", "/v1/meeting/start", {})             # a plugin from before: its consent is a click in Deban
print(json.dumps([first, shows()]))
""")
        self.assertEqual(out, [1, 1])

    def test_once_the_person_has_opened_it_it_is_an_ordinary_deban(self):
        out = self.run_copy("""
own()
who, uuid = recording()
life.person_opened()
pipeline.sound_now.update(computer="denied")
it.sound_trouble(pipeline.meeting_id, "computer-denied")
print(json.dumps(shows()))
""")
        self.assertEqual(out, 1)

    def test_each_fault_is_said_in_the_menu_bar_and_to_the_page_and_goes_when_mended(self):
        out = self.run_copy("""
own()
who, uuid = recording()
mid = pipeline.meeting_id
def fault():
    told.clear(); life.tick()
    said_to_page = [ask(who, "GET", at)[1].get("fault") for at in ("/v1/status", "/v1/meeting/" + uuid)]
    assert said_to_page[0] == said_to_page[1], said_to_page
    return [shows(), [w for w in told if w.startswith(("fault-", "mark-"))], said_to_page[0]]
seen = []
for name, spoil, mend in (
        ("mic", lambda: pipeline.sound_now.update(microphone="missing"), lambda: pipeline.sound_now.update(microphone="")),
        ("computer", lambda: pipeline.sound_now.update(computer="denied"), lambda: pipeline.sound_now.update(computer="")),
        ("maybe silent", lambda: pipeline.sound_now.update(computer="silent"), lambda: pipeline.sound_now.update(computer="")),
        ("room", lambda: setattr(pipeline, "room_stop", {"at": None}), lambda: setattr(pipeline, "room_stop", None))):
    spoil(); first = fault(); again = fault(); mend(); seen.append([name, first, again[1], fault()[1:]])
print(json.dumps(seen))
""")
        for name, code in (("mic", "mic"), ("computer", "computer"), ("maybe silent", None), ("room", "room")):
            row = next(each for each in out if each[0] == name)
            if code:
                self.assertEqual(row[1:], [[0, [f"fault-{code}-ja"], code], [], [["fault-none"], None]], name)
            else:
                self.assertEqual(row[1:], [[0, [], None], [], [[], None]], name)

    def test_lines_not_written_and_a_recording_lost_are_said_and_can_be_put_aside(self):
        out = self.run_copy("""
own()
who, uuid = recording()
mid = pipeline.meeting_id
life.unwritten_after = 0
line = {"row": {"meeting_id": mid}}
kept, pipeline.unsaved = pipeline.unsaved, [line]
told.clear(); later(2)
lines = [shows(), said("fault-")]
pipeline.unsaved = kept
pipeline.end_meeting(); settled(who, uuid); later(2)
told.clear()
pipeline.recording_notices[mid] = {"id": mid, "at": 0, "title": "", "text": False}
later(2)
lost = [shows(), said("fault-")]
told.clear(); it.fault_seen(); later(3)
aside = said("fault-")
told.clear(); pipeline.recording_notices[mid + 100] = dict(pipeline.recording_notices[mid]); later(2)
print(json.dumps([lines, lost, aside, said("fault-")]))
""")
        self.assertEqual(out, [[0, ["fault-lines-ja"]], [0, ["fault-lost-ja"]], ["fault-none"], ["fault-lost-ja"]])

    def test_a_meeting_ended_because_no_sound_came_is_said_by_every_copy(self):
        out = self.run_copy("""
seen = []
for value in (True, False):                          # the plugin's copy, then one installed by hand
    own(value)
    who, uuid = recording()
    pipeline.end_meeting(expected_mid=pipeline.meeting_id, cut_off="interrupted")
    settled(who, uuid); told.clear(); later(2)
    first = said("fault-")
    pipeline.recordings_waiting = lambda: 1; told.clear(); later(2); other = said("fault-")
    del pipeline.recordings_waiting
    life.dismissed.clear(); it.disconnect(); store.ask_again(); it.open(); it.quiet_until = 0
    seen.append([first, other])
print(json.dumps(seen))
""")
        self.assertEqual(out[0], [["fault-cut-ja"], ["fault-held-ja"]])
        self.assertEqual(out[1], [["fault-cut-ja"], []])

    def test_it_does_not_leave_by_itself_with_something_still_said(self):
        out = self.run_copy("""
own()
who, uuid = recording()
pipeline.end_meeting(expected_mid=pipeline.meeting_id, cut_off="interrupted")
settled(who, uuid); told.clear()
later(life.quit_after + 90)
stayed = said("gone")
it.fault_seen(); later(90)
print(json.dumps([stayed, said("gone")[:1]]))
""")
        self.assertEqual(out, [[], ["gone"]])

    def test_a_start_that_failed_is_said_and_brings_no_window_to_who_has_only_the_plugin(self):
        out = self.run_copy("""
seen = []
for value in (True, False):                          # the plugin's copy, then one installed by hand
    own(value); life.failure_shown = False; told.clear()
    pipeline.boot_error = {"code": "db_error"}
    later(2)
    seen.append([shows(), said("fault-")])
    pipeline.boot_error = None; later(2)
print(json.dumps(seen))
""")
        self.assertEqual(out, [[0, ["fault-start-ja"]], [1, []]])

    def test_every_new_fault_is_told_of_once_a_meeting_whatever_is_already_wrong(self):
        out = self.run_copy("""
own()
who, uuid = recording()
mid = pipeline.meeting_id
def step(spoil, seconds=2):
    told.clear(); spoil(); later(seconds)
    return [spoken(), ask(who, "GET", "/v1/status")[1].get("fault")]
def lines():
    life.unwritten_after = 0
    pipeline.unsaved = [{"row": {"meeting_id": mid}}]
seen = [step(lambda: pipeline.sound_now.update(computer="lost")),
        step(lambda: pipeline.sound_now.update(microphone="missing")),
        step(lambda: setattr(pipeline, "room_stop", {"at": 1})),
        step(lines, 3),
        step(lambda: pipeline.sound_now.update(computer="")),           # mended,
        step(lambda: pipeline.sound_now.update(computer="lost")),       # recorded again and gone again: news
        step(lambda: pipeline.sound_now.update(computer="reconnecting")),   # not had again in between
        step(lambda: pipeline.sound_now.update(computer="still_silent")),   # so not said twice
        step(lambda: setattr(pipeline, "room_stop", None)),
        step(lambda: pipeline.unsaved.clear())]
print(json.dumps(seen))
""")
        self.assertEqual(out, [
            [["fault-computer"], "computer"],
            [["fault-mic"], "mic"],                       # the microphone before the computer's sound
            [["fault-room"], "room"],                     # and no room before either
            [["note-lines"], "room"],                     # said though the mark stays with the first
            [[], "room"], [["note-computer"], "room"], [[], "room"], [[], "room"],
            [["mark-lines"], "lines"],
            [["mark-mic"], "mic"]])

    def test_a_microphone_the_person_left_out_is_said_once_and_is_no_lasting_fault(self):
        out = self.run_copy("""
own()
it.sound_is("sound microphone=denied computer=granted")
seen = []
for meeting in range(2):
    who, uuid = recording()
    told.clear()
    pipeline.sound_now.update(microphone="missing"); later(3)
    seen.append([spoken(), ask(who, "GET", "/v1/status")[1].get("fault")])
    pipeline.sound_now.update(microphone=""); pipeline.end_meeting(); settled(who, uuid)
    it.disconnect(); store.ask_again(); it.open(); it.quiet_until = 0; later(2)
# Allowed, and then not heard: that is a fault like any other. Left out again, said once more.
it.sound_is("sound microphone=granted computer=granted")
who, uuid = recording(); pipeline.sound_now.update(microphone="missing"); told.clear(); later(2)
seen.append(spoken())
it.sound_is("sound microphone=denied computer=granted"); told.clear(); later(2)
seen.append(sorted(spoken()))
print(json.dumps(seen))
""")
        self.assertEqual(out, [[["note-mic"], None], [[], None], ["fault-mic"], ["fault-none", "note-mic"]])

    def test_what_is_not_yet_written_is_marked_for_whoever_would_end_the_program(self):
        out = self.run_copy("""
home = door.pair_dir().parent
def marks():
    later(2)
    return ["unwritten" if (home / "unwritten").exists() else "", "recoverable" if (home / "recoverable").exists() else ""]
own(); seen = [marks()]
who, uuid = recording(); seen.append(marks())
pipeline.only_in_memory = lambda: True; seen.append(marks())      # ending it now would lose something
del pipeline.only_in_memory
pipeline.end_meeting(); settled(who, uuid); seen.append(marks())
pipeline.archiving_ids.add(999); seen.append(marks()); pipeline.archiving_ids.discard(999)
pipeline.unsaved.append({"row": {"meeting_id": 0}}); seen.append(marks()); pipeline.unsaved.clear()
seen.append(marks())
print(json.dumps(seen))
""")
        nothing, safe, memory = ["", ""], ["unwritten", "recoverable"], ["unwritten", ""]
        self.assertEqual(out, [nothing, safe, memory, nothing, safe, memory, nothing])


if __name__ == "__main__":
    unittest.main()
