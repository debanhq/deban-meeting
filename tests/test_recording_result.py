"""What there is of a meeting's recording, said the same way to History and to a
connected app, and what Deban does while a recording is only in memory.

The room left on the disk is stood in for, as in test_disk_full.py.
"""
import unittest

from test_connector import Case
from test_lifecycle import SETUP

ROOM = r"""
from app import disk_room, partial_audio, trash
left = [10 ** 11]
disk_room.free = lambda: left[0]
LOW = disk_room.STOP_LINE - 10 ** 6
config.update({"record_audio": True, "ui_lang": "en"})

def look():
    pipeline.check_room()
    for part in list(pipeline.halted.values()):
        part["done"].wait(10)

def hear(seconds=2.0):
    pipeline.recorder.feed("sys", np.zeros(int(16000 * seconds), dtype="float32"))

def told_of(who, uuid):
    v = ask(who, "GET", "/v1/meeting/" + uuid)[1]
    stopped = v["recording_stopped_at"]
    return [v["recording_saved"], v["recording_failed"], None if stopped is None else stopped > 0,
            v["recording_in_copy"]]

def after(who, uuid):
    settled(who, uuid)
    return told_of(who, uuid)

def history(uuid):
    d = window.get(f"/api/meeting/{number(uuid)}").json()
    stopped = d["recording_stopped_at"]
    return [d["recording_saved"], None if stopped is None else stopped > 0, d["recording"]]

def begin(who, seconds=2.0):
    uuid = start(who)
    db.execute("UPDATE utterances SET end_time=3.0 WHERE id=?", (say(uuid, "x"),))
    hear(seconds)
    return uuid

def end():
    pipeline.end_meeting(by_user=True)
    time.sleep(0.2)

def room_again():
    pipeline.PART_LEAVES, left[0] = 0, 10 ** 11
    for part in list(pipeline.halted.values()):
        part.pop("failed", None)
    look()
"""


class RecordingCase(Case):
    def run_room(self, code):
        return self.run_app(ROOM + code)


class WhatThereIsTests(RecordingCase):
    def test_stopped_during_the_meeting_and_written_at_once(self):
        out = self.run_room("""
who = pair(); uuid = begin(who)
before = told_of(who, uuid)
left[0] = LOW; look()
during = told_of(who, uuid)
at = ask(who, "GET", "/v1/meeting/" + uuid)[1]["recording_stopped_at"]
end()
ended = after(who, uuid)
same = ask(who, "GET", "/v1/meeting/" + uuid)[1]["recording_stopped_at"] == at
print(json.dumps([before, during, ended, same, history(uuid)]))
""")
        self.assertEqual(out, [[None, False, None, False], ["part", True, True, False], ["part", True, True, False],
                               True, ["part", True, "saved"]])

    def test_a_meeting_never_recorded(self):
        out = self.run_room("""
who = pair()
left[0] = LOW
uuid = begin(who, 0)
during = told_of(who, uuid)
end()
spoken = [during, after(who, uuid), history(uuid)]
time.sleep(0.3)
uuid = start(who)                                  # and one with not a line in it
end()
print(json.dumps([spoken, after(who, uuid), history(uuid)]))
""")
        none = ["none", True, None, False]
        self.assertEqual(out, [[none, none, ["none", None, "lost"]], none, ["none", None, "lost"]])

    def test_written_after_the_meeting_what_is_said_follows(self):
        out = self.run_room("""
who = pair(); uuid = begin(who)
pipeline.PART_LEAVES = 10 ** 12                    # no room to write what was recorded
left[0] = LOW; look()
during = told_of(who, uuid)
end()
held = [during, after(who, uuid), history(uuid)]
room_again()
print(json.dumps([held, after(who, uuid), history(uuid)]))
""")
        self.assertEqual(out, [[[None, False, True, False], ["none", True, True, True], ["none", True, "copy_part"]],
                               ["part", True, True, False], ["part", True, "saved"]])

    def test_written_whole_after_the_meeting_although_the_copy_had_stopped(self):
        out = self.run_room("""
who = pair(); uuid = begin(who)
pipeline.recorder.unprotected = pipeline.recorder.mirror.failed = True   # the copy stopped; memory did not
pipeline.PART_LEAVES = 10 ** 12
end()
held = after(who, uuid)
room_again()
from app import connector_store
print(json.dumps([held, after(who, uuid), history(uuid), connector_store.verdict(uuid).get("recording")]))
""")
        self.assertEqual(out, [["none", True, None, True], ["full", False, None, False], ["full", None, "saved"], None])

    def test_only_the_first_part_came_back_from_the_copy(self):
        out = self.run_room("""
who = pair(); uuid = begin(who)
pipeline.recorder.mirror.failed = True
pipeline.recorder.unprotected = True
save = pipeline.recorder.save_segment
def full(*a, **k): raise OSError(28, "No space left on device")
pipeline.recorder.save_segment = full
end()
held = after(who, uuid)
pipeline.recorder.save_segment = save
pipeline.halted.clear(); pipeline.recording_lost.clear(); pipeline.recordings_lost.clear()   # as after a quit
partial_audio.recover(db, pipeline.recorder)
print(json.dumps([held, after(who, uuid), history(uuid)]))
""")
        self.assertEqual(out, [["none", True, None, True], ["part", True, True, False], ["part", True, "saved"]])

    def test_nothing_to_say_without_a_recording_and_full_when_it_is_whole(self):
        out = self.run_room("""
who = pair(); uuid = begin(who)
during = told_of(who, uuid)
end()
whole = [during, after(who, uuid), history(uuid)]
time.sleep(0.3)
config.update({"record_audio": False})
uuid = start(who); say(uuid, "x")
during = told_of(who, uuid)
left[0] = LOW; look()
stopped = told_of(who, uuid)
end()
print(json.dumps([whole, during, stopped, after(who, uuid)]))
""")
        nothing = [None, False, None, False]
        self.assertEqual(out, [[nothing, ["full", False, None, False], ["full", None, "saved"]], nothing, nothing, nothing])


class CardsWhileStoppedTests(RecordingCase):
    def test_the_cards_and_the_notification_are_told_that_the_recording_is_off(self):
        out = self.run_app(SETUP + ROOM + """
who, uuid = plugin_meeting()
life.long_after = life.idle_after = 0; T.idle = 10 ** 6
life.answer_within = 10 ** 7
later(life.gone_after + 4)                         # the plugin is gone, and nobody is at the computer
def asked_word():
    return [w for w in told if w.startswith("ask-")][-1]
before = [state()["still"]["off"], asked_word()]
left[0] = LOW; look()
told.clear(); later(life.remind_after + 4)
after_stop = [state()["still"]["off"], asked_word()]
life.question, life.long_after = None, 10 ** 9
later(4)
print(json.dumps([before, after_stop, state()["away"]["off"]]))
""")
        self.assertEqual(out, [[False, "ask-en"], [True, "ask-en-off"], True])


    def test_the_card_about_an_ending_is_told_that_the_recording_had_stopped(self):
        out = self.run_app(SETUP + ROOM + """
who, uuid = plugin_meeting()
left[0] = LOW; look()
life.long_after = life.idle_after = 0; T.idle = 10 ** 6
life.answer_within = 5
later(life.gone_after + 4); later(20)
settled(who, uuid)
first = [state()["notice"], state().get("ended_off")]
left[0] = 10 ** 11
it.notice = ""
print(json.dumps([first, state().get("ended_off")]))
""")
        self.assertEqual(out, [["unattended_ended", True], None])

HELD = SETUP + ROOM + r"""
life.for_plugin = True
who = pair(); life.tick()
uuid = begin(who)
pipeline.PART_LEAVES = 10 ** 12
left[0] = LOW; look()
end(); settled(who, uuid)
told.clear(); life.heard(); life.tick()
access.set_shell_key("k" * 40)
def status():
    return window.get("/api/shell/status", headers={"Authorization": "Deban-Shell " + "k" * 40}).json()
"""


class HeldRecordingTests(RecordingCase):
    def test_deban_does_not_leave_by_itself_and_says_so_once(self):
        out = self.run_app(HELD + """
window.post("/api/recording-warning/seen")
for n in list(pipeline.recording_notices):
    window.post(f"/api/meeting/{n}/recording-notice/seen")
told.clear()
later(100); early = [state()["notice"], leaving()]
later(100); shown = [state()["notice"], leaving(), told.count("show")]
later(600); still = [state()["notice"], told.count("show"), leaving()]
window.post("/api/connector/notice-seen")
later(600); seen_once = [state()["notice"], told.count("show"), leaving()]
room_again()
later(10)
print(json.dumps([early, shown, still, seen_once, leaving()[:1], status()["held"]]))
""")
        self.assertEqual(out, [["", []], ["recording_waiting", [], 1], ["recording_waiting", 1, []],
                               ["", 1, []], ["gone"], 0])

    def test_the_notice_goes_by_itself_once_the_recording_is_written(self):
        out = self.run_app(HELD + """
later(200); up = state()["notice"]
told.clear(); room_again(); later(2)
print(json.dumps([up, state()["notice"], "putaway" in told]))
""")
        self.assertEqual(out, ["recording_waiting", "", True])

    def test_the_persons_own_quit_is_followed_and_the_app_is_told_what_is_waiting(self):
        out = self.run_app(HELD + """
before = status()["held"]
answer = ask(who, "POST", "/v1/quit", {})[0]
later(16)
print(json.dumps([before, answer, leaving()[:1]]))
""")
        self.assertEqual(out, [1, 200, ["quit"]])

    def test_the_app_is_told_that_a_recording_is_held_until_it_is_written(self):
        out = self.run_room("""
who = pair()
def held(uuid):
    return ask(who, "GET", "/v1/meeting/" + uuid)[1]["recording_held"]
stopped = begin(who)                              # stops during the meeting, and no room to write
pipeline.PART_LEAVES = 10 ** 12
left[0] = LOW; look()
during = held(stopped)
end(); settled(who, stopped)
after = held(stopped)
room_again(); settled(who, stopped)
written = held(stopped)
left[0] = 10 ** 11
full_at_end = begin(who)                          # no stop: the disk has no room when it ends
pipeline.PART_LEAVES = 10 ** 12
end(); settled(who, full_at_end)
print(json.dumps([during, after, written, held(full_at_end)]))
""")
        self.assertEqual(out, [False, True, False, True])

    def test_a_quit_that_is_not_gone_through_with_is_told_once_and_not_again(self):
        out = self.run_app(HELD + """
ask(who, "POST", "/v1/quit", {})
later(16); first = leaving()
later(200); again = leaving()                     # "Cancel" in the app's box: the plugin still beats
print(json.dumps([first.count("quit"), again.count("quit"), life.quit_wanted]))
""")
        self.assertEqual(out, [1, 1, False])

    def test_one_of_a_deleted_meeting_keeps_nothing_waiting(self):
        out = self.run_app(HELD + """
window.delete(f"/api/meeting/{number(uuid)}")
look(); told.clear(); later(200)
print(json.dumps([status()["held"], state()["notice"], leaving()[:1]]))
""")
        self.assertEqual(out, [0, "", ["gone"]])


if __name__ == "__main__":
    unittest.main()
