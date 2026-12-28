"""The language a connected app says a meeting is to be held in (app/connector.py),
saved by the start itself (server.meeting_start). The plugin's side of a request is
written out in test_connector."""
import unittest

from test_connector import Case

HELPERS = r"""
from app import connector as door_code
told = []
publish = door_code.bus.publish
def heard(event, *args, **kwargs):
    if event.get("type") == "settings":
        told.append(event["src_lang"])
    return publish(event, *args, **kwargs)
door_code.bus.publish = heard
config.update({"src_lang": "ja", "out_lang": "zh", "first_lang": "kept"})
me = pair()
def go(**body):
    return ask(me, "POST", "/v1/meeting/start", body)
def outcome(answer):
    seen = ask(me, "GET", "/v1/request/" + answer["request"])[1]
    return seen["status"], seen.get("reason")
def status():
    return ask(me, "GET", "/v1/status")[1]
def finish():
    uuid = status()["meeting"]
    ask(me, "POST", f"/v1/meeting/{uuid}/end", {})
    settled(me, uuid)
def kept():
    return [config.get("src_lang"), config.get("out_lang"), config.get("first_lang")]
def on_disk():
    stored = json.loads((config.DATA_DIR / "config.json").read_text())
    return [stored.get(key) for key in ("src_lang", "out_lang", "first_lang")]
def new_installation(first):                        # nobody has been asked yet
    config.update({"first_lang": first})
def shown():
    return window.get("/api/connector/state").json()["start"]
"""


class MeetingLanguageTests(Case):
    def check(self, code):
        return self.run_app(HELPERS + code)

    def test_status_says_it_during_a_meeting_too_and_never_guesses(self):
        out = self.check("""
before = status()
go(consent=True)
during = status()
finish()
new_installation("ja")                              # not asked yet, the system's language is known
known = status()["meeting_language"]
new_installation("none")                            # and where it is not
print(json.dumps(["meeting_language" in before["features"], before["meeting_language"], during["meeting_language"],
                  known, status()["meeting_language"]]))
""")
        self.assertEqual(out, [True, "ja", "ja", "ja", ""])

    def test_a_start_that_names_it_goes_straight_on_saves_it_and_the_window_is_told(self):
        for first in ("kept", "ja", "none"):
            with self.subTest(first=first):
                out = self.check(f"""
new_installation({first!r})
code, answer = go(consent=True, meeting_language="zh")
print(json.dumps([code, outcome(answer), kept()[0], kept()[2], status()["meeting_language"], told,
                  config.language_to_ask()]))
""")
                self.assertEqual(out, [200, ["started", None], "zh", "kept", "zh", ["zh"], None])

    def test_only_the_three_languages_are_taken(self):
        out = self.check("""
codes = [go(consent=True, meeting_language=value) for value in ("fr", "zh-Hant", "", "JA", 1, None, ["ja"])]
print(json.dumps([codes, kept(), status()["meeting"]]))
""")
        codes, language, meeting = out
        self.assertEqual({(code, body["error"]) for code, body in codes}, {(400, "fields")})
        self.assertEqual((language, meeting), (["ja", "zh", "kept"], None))

    def test_waiting_for_the_window_it_is_shown_there_and_saved_only_at_the_start(self):
        out = self.check("""
new_installation("ja")
code, answer = go(meeting_language="en")
card, before = shown(), [kept(), list(told)]
window.post(f"/api/connector/start/{answer['request']}/confirm")
print(json.dumps([answer["status"], card, before, outcome(answer), kept()[0], kept()[2], told]))
""")
        state, card, before, after, language, first, told = out
        self.assertEqual((state, card["meeting_language"], before), ("waiting", "en", [["ja", "zh", "ja"], []]))
        self.assertEqual((after, language, first, told), (["started", None], "en", "kept", ["en"]))

    def test_an_app_that_names_none_goes_by_what_is_kept(self):
        out = self.check("""
code, answer = go(consent=True)
print(json.dumps([answer["status"], kept(), told]))
""")
        self.assertEqual(out, ["started", ["ja", "zh", "kept"], []])

    def test_an_app_that_names_none_waits_for_the_window_where_the_person_is_still_to_be_asked(self):
        for first in ("ja", "none"):
            with self.subTest(first=first):
                out = self.check(f"""
new_installation({first!r})
code, answer = go(consent=True)
print(json.dumps([answer["status"], sorted(shown()), window.get("/api/consent").json()["language"], status()["meeting"]]))
""")
                self.assertEqual(out, ["waiting", ["id"], {"selected": "ja" if first == "ja" else ""}, None])

    def test_where_it_cannot_be_saved_nothing_is_started(self):
        out = self.check("""
real = config._write
def no_room(*args):
    raise OSError(28, "no space left")
config._write = no_room
code, answer = go(consent=True, meeting_language="zh")
config._write = real
print(json.dumps([outcome(answer), kept(), on_disk(), status()["meeting"],
                  db.query_one("SELECT COUNT(*) c FROM meetings")["c"], told]))
""")
        self.assertEqual(out, [["failed", "not_saved"], ["ja", "zh", "kept"], ["ja", "zh", "kept"], None, 0, []])

    def test_where_no_meeting_comes_of_it_nothing_kept_changes(self):
        out = self.check("""
def nothing_to_hear(mid):
    raise RuntimeError("no sound")
real_capture, server.desktop_capture.start = server.desktop_capture.start, nothing_to_hear
new_installation("ja")
code, answer = go(consent=True, meeting_language="zh")
failed = [outcome(answer), kept(), on_disk()]
server.desktop_capture.start = real_capture
it.quiet_until = 0
code, answer = go(meeting_language="zh")            # waits for the window, which says no
window.post(f"/api/connector/start/{answer['request']}/cancel")
denied = [outcome(answer)[0], kept()]
it.quiet_until = 0
window.post("/api/meeting/start", json={"consent": True, "meeting_language": "ja"})   # one going on in Deban
busy = [go(consent=True, meeting_language="zh")[0], kept()]
print(json.dumps([failed, denied, busy]))
""")
        failed, denied, busy = out
        self.assertEqual(failed, [["failed", "capture_unavailable"], ["ja", "zh", "ja"], ["ja", "zh", "ja"]])
        self.assertEqual(denied, ["denied", ["ja", "zh", "ja"]])
        self.assertEqual(busy, [409, ["ja", "zh", "kept"]])


if __name__ == "__main__":
    unittest.main()
