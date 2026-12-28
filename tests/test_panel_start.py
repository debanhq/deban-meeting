"""A meeting started from the Orca panel: the person's "consent obtained — start"
comes with the request, nothing is shown, and who said so and when is kept."""
import unittest

from test_connector import Case
from test_data_layer import ROOT

SETUP = r"""
told = []
it._tell = told.append                              # what the Mac app would be told

def start_from_panel(who, body={"consent": True}):
    status, answer = ask(who, "POST", "/v1/meeting/start", body)
    return status, answer

def kept(uuid):
    row = db.query_one("SELECT consent_at, consent_via, consent_by, consent_app FROM meetings WHERE uuid=?", (uuid,))
    return [row["consent_at"] is not None and abs(row["consent_at"] - time.time()) < 30, row["consent_via"], row["consent_by"],
            row["consent_app"]]
"""


class PanelStartTests(Case):
    def run_panel(self, code):
        return self.run_app(SETUP + code)

    def test_agreed_in_the_panel_starts_at_once_and_is_noted(self):
        out = self.run_panel("""
config.update({"self_name": "Sato"})
who = pair(); told.clear()
status, answer = start_from_panel(who)
seen = ask(who, "GET", "/v1/request/" + answer["request"])[1]
print(json.dumps([status, answer["status"], seen["status"], pipeline.state, state()["start"], told.count("show"),
                  kept(seen["meeting"])[:3], kept(seen["meeting"])[3] == who[0]]))
""")
        # Said by that connection's page: not put down as though the owner had clicked in Deban.
        self.assertEqual(out, [200, "started", "started", "recording", None, 0, [True, "panel", ""], True])

    def test_without_it_the_window_asks_as_before_and_that_is_noted_too(self):
        out = self.run_panel("""
who = pair(); told.clear()
status, answer = start_from_panel(who, {})
before = [status, answer["status"], pipeline.state, state()["start"] is not None, told.count("show")]
window.post(f"/api/connector/start/{answer['request']}/confirm")
meeting = ask(who, "GET", "/v1/request/" + answer["request"])[1]["meeting"]
print(json.dumps([before, kept(meeting)[:3], kept(meeting)[3] == who[0]]))
""")
        self.assertEqual(out, [[200, "waiting", "idle", True, 1], [True, "window", ""], True])

    def test_only_a_plain_yes_counts(self):
        out = self.run_panel("""
who = pair()
print(json.dumps([start_from_panel(who, body)[0] for body in
                  ({"consent": False}, {"consent": 1}, {"consent": "true"}, {"consent": True, "record": False})]
                 + [pipeline.state]))
""")
        self.assertEqual(out, [400, 400, 400, 400, "idle"])

    def test_the_same_refusals_hold(self):
        out = self.run_panel("""
who = pair()
pipeline.start_meeting()                                               # the person's own
busy = start_from_panel(who)[1]["error"]
pipeline.end_meeting(); settled_ = [time.sleep(0.5)]
store.stop_asking()
off = start_from_panel(who)[1]["error"]
store.ask_again(); it.quiet_until = 0
pipeline.ready = False
print(json.dumps([busy, off, start_from_panel(who)[1]["error"]]))
""")
        self.assertEqual(out, ["not_now", "turned_off", "not_ready"])

    def test_the_status_says_that_this_deban_takes_it_and_what_is_not_agreed_to(self):
        out = self.run_panel("""
who = pair()
first = ask(who, "GET", "/v1/status")[1]
class Connection: provider, base_url = "openai", ""          # configured in Deban, its notice never answered
type(pipeline.llm).connection = property(lambda self: Connection())
second = ask(who, "GET", "/v1/status")[1]
print(json.dumps(["consent" in first["features"], first["ai_pending"], second["ai_pending"]]))
""")
        self.assertEqual(out, [True, False, True])


class DisconnectFromThePanelTests(Case):
    def run_panel(self, code):
        return self.run_app(SETUP + code)

    def test_the_key_stops_at_once_and_the_next_connection_takes_a_click(self):
        out = self.run_panel("""
who = pair(); told.clear()
status, answer = ask(who, "POST", "/v1/disconnect", {})
after = [ask(who, "GET", "/v1/status")[0], state()["connection"], state()["stopped"], told.count("show")]
it.launch_pair, it.lifecycle.for_plugin = None, True
secret, pair_id = begin_pairing()                  # asked again: in the window, not at once
print(json.dumps([status, answer["state"], after, state()["pair"] is not None, store.connected()]))
""")
        self.assertEqual(out, [200, "disconnected", [401, None, False, 0], True, False])

    def test_a_meeting_being_recorded_goes_on_and_is_treated_as_left_behind(self):
        out = self.run_panel("""
import app.lifecycle
who = pair(); told.clear()
uuid = start(who)
mid = pipeline.meeting_id
it.lifecycle.tick()
features = ask(who, "GET", "/v1/status")[1]["features"]
ask(who, "POST", "/v1/disconnect", {})
told.clear()
it.lifecycle.tick()                                # no waiting for it to fall silent: it has said so
away = state().get("away")
row = db.query_one("SELECT status FROM meetings WHERE id=?", (mid,))
print(json.dumps(["disconnect" in features, pipeline.state, pipeline.meeting_id == mid, row["status"],
                  away is not None, window.post("/api/connector/end").status_code, pipeline.state]))
""")
        self.assertEqual(out, [True, "recording", True, "live", True, 200, "idle"])


class DisconnectAndStartTogetherTests(Case):
    def run_panel(self, code):
        return self.run_app(SETUP + code)

    def test_disconnected_while_the_meeting_was_starting_it_is_left_behind(self):
        out = self.run_panel("""
who = pair()
it.lifecycle.tick()
real = it._start_meeting
def start_and_lose_the_app():
    it.disconnect_by_app(who[0])                     # pressed while capture was coming up
    return real()
it._start_meeting = start_and_lose_the_app
start_from_panel(who)
it.lifecycle.tick()
print(json.dumps([pipeline.state, state().get("away") is not None]))
""")
        self.assertEqual(out, ["recording", True])

    def test_a_start_let_in_just_before_the_disconnect_does_not_begin(self):
        out = self.run_panel("""
who = pair()
it.disconnect_by_app(who[0])                          # after the signature was checked
try:
    it.ask_to_start(who[0], agreed=True); refused = None
except door.Refused as error:
    refused = error.reason
print(json.dumps([refused, pipeline.state, db.query_one("SELECT COUNT(*) c FROM meetings")["c"]]))
""")
        self.assertEqual(out, ["not_authorised", "idle", 0])

    def test_a_disconnect_that_cannot_be_written_is_not_done_and_says_so(self):
        out = self.run_panel("""
who = pair()
real = store.tempfile.mkstemp
def full(*a, **k): raise OSError(28, "No space left on device")
store.tempfile.mkstemp = full
status, answer = ask(who, "POST", "/v1/disconnect", {})
still = [ask(who, "GET", "/v1/status")[0], store.connected()]
store.tempfile.mkstemp = real
print(json.dumps([status, answer, still, ask(who, "POST", "/v1/disconnect", {})[1], ask(who, "GET", "/v1/status")[0]]))
""")
        self.assertEqual(out, [200, {"state": "connected", "saved": False, "recording": False}, [200, True],
                               {"state": "disconnected", "saved": True, "recording": False}, 401])

    def test_the_answer_says_whether_a_meeting_goes_on(self):
        out = self.run_panel("""
who = pair(); start(who)
print(json.dumps(ask(who, "POST", "/v1/disconnect", {})[1]["recording"]))
""")
        self.assertEqual(out, True)


class EveryStartIsSaidTests(Case):
    def test_each_start_tells_the_mac_app_whoever_began_it(self):
        out = self.run_app(SETUP + """
from app import localization, shell
words = []
os.environ["MC_SHELL_WINDOW"] = "1"
shell.from_app = lambda: True
shell.tell_app = words.append
localization.language = lambda: "ja"
def said():
    return [w for w in words if w.startswith(("recording", "paused", "idle", "began"))]
who = pair()
ask(who, "POST", "/v1/meeting/start", {"consent": True})
pipeline.pause(); pipeline.resume()                      # no second start
ask(who, "POST", "/v1/meeting/" + db.query_one("SELECT uuid FROM meetings WHERE id=?", (pipeline.meeting_id,))["uuid"] + "/end", {})
window.post("/api/meeting/start", json={"consent": True})   # one of the person's own
window.post("/api/meeting/end")
print(json.dumps(said()))
""")
        self.assertEqual(out, ["recording", "began-ja", "paused", "recording", "idle", "recording", "began-ja", "idle"])

    def test_the_menu_bar_is_told_of_every_pause_and_of_every_going_on(self):
        out = self.run_app(SETUP + """
import time
from app import shell
from app.connector import connector
words, seen = [], []
os.environ["MC_SHELL_WINDOW"] = "1"
shell.from_app = lambda: True
shell.tell_app = words.append
def after(what):
    told = [w for w in words if w in ("recording", "paused", "idle")]
    del words[:]
    seen.append([what, told, pipeline.state])
who = pair()
ask(who, "POST", "/v1/meeting/start", {"consent": True}); after("app starts")
uuid = db.query_one("SELECT uuid FROM meetings WHERE id=?", (pipeline.meeting_id,))["uuid"]
def app(action):
    ask(who, "POST", f"/v1/meeting/{uuid}/{action}", {})
app("pause"); after("app pauses")
app("resume"); after("app goes on")
window.post("/api/meeting/pause"); after("window pauses")
window.post("/api/meeting/pause"); after("window pauses again")
app("resume"); after("app may not go on")
connector.resume_from_menu(); after("menu goes on")
app("pause"); after("app pauses")
window.post("/api/meeting/resume"); after("window goes on")
window.post("/api/meeting/pause"); connector.end_from_menu(); after("ended from the menu while paused")
connector.resume_from_menu(); after("nothing to go on with")
window.post("/api/meeting/start", json={"consent": True}); window.post("/api/meeting/pause"); after("the person's own")
window.post("/api/meeting/end"); after("ended in the window while paused")
window.post("/api/meeting/start", json={"consent": True}); window.post("/api/meeting/pause"); del words[:]
pipeline.capture_seen = None
pipeline.last_activity = time.time() - 10 ** 6
pipeline._auto_end_check(); after("ended by itself while paused")
print(json.dumps(seen))
""")
        self.assertEqual(out, [
            ["app starts", ["recording"], "recording"], ["app pauses", ["paused"], "paused"],
            ["app goes on", ["recording"], "recording"], ["window pauses", ["paused"], "paused"],
            ["window pauses again", [], "paused"], ["app may not go on", [], "paused"],
            ["menu goes on", ["recording"], "recording"], ["app pauses", ["paused"], "paused"],
            ["window goes on", ["recording"], "recording"],
            ["ended from the menu while paused", ["paused", "idle"], "idle"],
            ["nothing to go on with", [], "idle"], ["the person's own", ["recording", "paused"], "paused"],
            ["ended in the window while paused", ["idle"], "idle"],
            ["ended by itself while paused", ["idle"], "idle"]])

    def test_the_menu_bar_changes_its_language_with_the_meeting_going(self):
        out = self.run_app(SETUP + """
from app import config, shell
import app.connector as door
from app.connector import connector
words = []
os.environ["MC_SHELL_WINDOW"] = "1"
shell.from_app = lambda: True
shell.tell_app = words.append
config.update({"ui_lang": "ja"})
def told():
    said = [w for w in words if w.startswith(("recording", "paused", "idle", "began", "speak"))]
    del words[:]
    return said
seen = []
window.post("/api/settings", json={"ui_lang": "en"}); seen.append(told())          # no meeting: nothing to change
window.post("/api/meeting/start", json={"consent": True}); seen.append(told())
window.post("/api/settings", json={"ui_lang": "zh"}); seen.append(told())          # chosen in the window
window.post("/api/settings", json={"ui_lang": "zh"}); seen.append(told())
window.post("/api/meeting/pause"); told()
door.own_copy = lambda: True
connector.speak("en"); seen.append(told())                                          # the panel's, in the plugin's copy
# The warning's line is said again in the new language, though it warns of the same.
life = connector.lifecycle
connector._tell = words.append                      # the warnings go this way
life.faults = lambda pipeline: [("cut", 1)]
life.notified, life.dismissed, life.told_fault = set(), set(), None
life._watch_fault(pipeline); del words[:]
life._watch_fault(pipeline); again = [w for w in words if w.startswith(("fault", "mark"))]; del words[:]
del words[:]
connector.speak("ja")                             # the watch may say it before the call below does
life._watch_fault(pipeline); changed = [w for w in words if w.startswith(("fault", "mark"))]
print(json.dumps([seen, again, changed]))
""")
        self.assertEqual(out, [[[], ["recording", "began-en"], ["speak-zh"], [], ["speak-en"]], [], ["mark-cut-ja"]])

    def test_resume_chosen_in_the_menu_bar_reaches_the_service_and_is_no_word_to_quit(self):
        out = self.run_app(SETUP + """
import time
from app import shell
lines, heard = iter(["resume"]), []
def next_line():
    line = next(lines, None)
    if line is None:
        time.sleep(30)
    return line
shell._next_line = next_line
shell.when_told_to_quit(lambda: heard.append("quit"), asked_to_resume=lambda: heard.append("resume"))
time.sleep(0.3)
print(json.dumps(heard))
""")
        self.assertEqual(out, ["resume"])
        main = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn("connector.resume_from_menu()", main)


if __name__ == "__main__":
    unittest.main()
