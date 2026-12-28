"""A meeting started from the Orca panel: the person's "consent obtained — start"
comes with the request, nothing is shown, and who said so and when is kept."""
import unittest

from test_connector import Case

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
    return [w for w in words if w.startswith(("recording", "idle", "began"))]
who = pair()
ask(who, "POST", "/v1/meeting/start", {"consent": True})
pipeline.pause(); pipeline.resume()                      # no second start
ask(who, "POST", "/v1/meeting/" + db.query_one("SELECT uuid FROM meetings WHERE id=?", (pipeline.meeting_id,))["uuid"] + "/end", {})
window.post("/api/meeting/start", json={"consent": True})   # one of the person's own
window.post("/api/meeting/end")
print(json.dumps(said()))
""")
        self.assertEqual(out, ["recording", "began-ja", "idle", "recording", "began-ja", "idle"])


if __name__ == "__main__":
    unittest.main()
