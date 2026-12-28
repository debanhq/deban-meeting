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
first = [shows(), said("away"), pipeline.state]
it.end_from_menu()
def stored():
    return db.query_one("SELECT status FROM meetings WHERE uuid=?", (uuid,))["status"]
for _ in range(100):
    if stored() == "done": break
    time.sleep(0.05)
print(json.dumps([first, pipeline.state, stored() == "done"]))
""")
        self.assertEqual(out, [[0, ["away-ja"], "recording"], "idle", True])

    def test_still_there_is_asked_without_a_window_and_answered_from_the_menu_bar(self):
        out = self.run_copy("""
own()
who, uuid = recording()
life.long_after = life.idle_after = 0; life.idle = lambda: 10 ** 6; life.answer_within = 10 ** 7
later(life.gone_after + 4)
asked = [shows(), said("ask-")[:1], life.question is not None]
it.still_there_from_menu()
print(json.dumps([asked, life.question, pipeline.state]))
""")
        self.assertEqual(out, [[0, ["ask-ja"], True], None, "recording"])

    def test_ended_for_want_of_an_answer_and_a_waiting_recording_are_notifications(self):
        out = self.run_copy("""
own()
who, uuid = recording()
life.long_after = life.idle_after = 0; life.idle = lambda: 10 ** 6; life.answer_within = 5
later(life.gone_after + 30)
ended = [shows(), said("ended"), pipeline.state]
told.clear()
life.said_held = False; it.notice = ""
life._say_held()
print(json.dumps([ended, shows(), said("held")]))
""")
        self.assertEqual(out, [[0, ["ended-ja"], "idle"], 0, ["held-ja"]])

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


if __name__ == "__main__":
    unittest.main()
