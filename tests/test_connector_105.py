"""What the plugin's panel got in 1.0.5: when a meeting was paused, whether sound
files are kept and showing one, the plugin's own earlier meetings after it was
installed again, and the language of the panel.

The plugin's side of a request is written out in test_connector."""
import pathlib
import subprocess
import tempfile
import unittest

from test_connector import Case
from test_data_layer import ROOT, run
from test_plugin_copy import SETUP

MORE = r"""
from app import localization, shell
def copy(who):
    return ask(who, "GET", "/v1/meetings")[1]
def view(who, uuid):
    return ask(who, "GET", "/v1/meeting/" + uuid)
def end(who, uuid):
    assert ask(who, "POST", f"/v1/meeting/{uuid}/end", {})[0] == 200
    return settled(who, uuid)
def meeting(who):
    uuid = start(who)
    say(uuid, "kept words")
    end(who, uuid)
    return uuid
def sound_file(uuid, folder=None):
    path = (folder or config.DATA_DIR / "audio") / f"meeting-{number(uuid)}.wav"
    path.write_bytes(b"RIFF")
    db.insert("audio_segments", {"meeting_id": number(uuid), "path": str(path), "start_off": 0, "duration": 1.0})
    return path
shown = []
door.show_in_finder = lambda path: shown.append(str(path)) or True      # never Finder itself
"""


class Test105(Case):
    def run_copy(self, code):
        return self.run_app(SETUP + MORE + code)


class PauseTests(Test105):
    def test_each_pause_is_given_with_where_and_when_it_was(self):
        out = self.run_copy("""
me = pair()
mine = start(me)
pipeline.meeting_started -= 100                                # a hundred seconds in
before = view(me, mine)[1]["pauses"]
ask(me, "POST", f"/v1/meeting/{mine}/pause", {})
ask(me, "POST", f"/v1/meeting/{mine}/pause", {})               # already paused: no second one
open_one = view(me, mine)[1]["pauses"]
in_row = json.loads(db.query_one("SELECT pauses FROM meetings WHERE uuid=?", (mine,))["pauses"])
time.sleep(0.2)
ask(me, "POST", f"/v1/meeting/{mine}/resume", {})
window.post("/api/meeting/pause")                              # the person, in Deban
time.sleep(0.1)
ending = end(me, mine)                                         # ended while paused
print(json.dumps([before, open_one, in_row, ending["pauses"], time.time()]))
""")
        before, open_one, in_row, ended, now = out
        self.assertEqual(before, [])
        self.assertEqual(open_one, in_row)                     # on disk at once, for a crash
        self.assertEqual(len(open_one), 1)
        self.assertIsNone(open_one[0]["to"])
        self.assertAlmostEqual(open_one[0]["at"], 100, delta=2)
        self.assertEqual(len(ended), 2)
        first, second = ended
        self.assertEqual((first["at"], first["from"]), (open_one[0]["at"], open_one[0]["from"]))
        self.assertGreaterEqual(first["to"] - first["from"], 0.19)
        self.assertAlmostEqual(second["at"], 100, delta=2)     # the first pause is not on the captions' time line
        self.assertGreaterEqual(second["to"], second["from"])
        self.assertLess(now - second["to"], 10)

    def test_a_pause_cut_off_by_a_crash_has_no_end_and_old_rows_have_none(self):
        with tempfile.TemporaryDirectory() as data_dir:
            first = run(PRELUDE_HERE + """
me = pair()
mine = start(me)
say(mine, "kept words")
ask(me, "POST", f"/v1/meeting/{mine}/pause", {})
print(json.dumps([me[0], me[1].hex(), mine]))
sys.stdout.flush()
os._exit(0)                                                    # Deban is gone without a word
""", pathlib.Path(data_dir))
            cid, key, mine = first
            out = run(PRELUDE_HERE + f"""
it.open()
me = ({cid!r}, bytes.fromhex({key!r}))
old = db.insert("meetings", {{"title": "old", "started_at": 1.0, "created_at": 1.0, "status": "done"}})
db.execute("UPDATE meetings SET pauses=NULL WHERE id=?", (old,))
pipeline._close_left_open([])
got = view(me, {mine!r})[1]
rows = [pipeline.pauses_of(old, db.query_one("SELECT * FROM meetings WHERE id=?", (old,))),
        pipeline.pauses_of(old, {{}}), pipeline.pauses_of(old, {{"pauses": "not json"}})]
print(json.dumps([got["state"], got["pauses"], rows]))
""", pathlib.Path(data_dir))
        state, pauses, rows = out
        self.assertEqual(state, "incomplete")
        self.assertEqual(len(pauses), 1)
        self.assertIsNone(pauses[0]["to"])
        self.assertEqual(rows, [[], [], []])


class KeptSoundTests(Test105):
    def test_the_windows_choice_for_one_meeting_leaves_the_setting_the_plugin_reads(self):
        out = self.run_copy("""
me = pair()
kept = lambda: [config.get("record_audio"), ask(me, "GET", "/v1/status")[1]["saves_audio"]]
def in_window(record):
    mid = window.post("/api/meeting/start", json={"record": record, "consent": True}).json()["meeting_id"]
    chosen = pipeline.cur_record
    window.post("/api/meeting/end")
    while pipeline.archiving_ids: time.sleep(.05)
    return chosen
def by_plugin():
    one = start(me)
    saved = view(me, one)[1]["saves_audio"]
    end(me, one)
    return saved
out = {"on_once": in_window(True), "after": kept(), "plugin": by_plugin()}
ask(me, "POST", "/v1/setup/saves_audio", {"on": True})
out["off_once"] = in_window(False)
out["remembered"] = kept()
out["plugin_again"] = by_plugin()
print(json.dumps(out))
""")
        self.assertEqual(out, {"on_once": True, "after": [False, False], "plugin": False,
                               "off_once": False, "remembered": [True, True], "plugin_again": True})

    def test_the_switch_is_decks_own_setting_and_changes_the_next_meeting_only(self):
        out = self.run_copy("""
me = pair()
status = lambda: ask(me, "GET", "/v1/status")[1]
out = {"features": status()["features"], "first": status()["saves_audio"]}
one = start(me)
out["set"] = ask(me, "POST", "/v1/setup/saves_audio", {"on": True})
out["during"] = [view(me, one)[1]["saves_audio"], status()["saves_audio"], window.get("/api/settings").json()["record_audio"]]
end(me, one)
two = start(me)
out["second"] = view(me, two)[1]["saves_audio"]
end(me, two)
out["bad"] = [ask(me, "POST", "/v1/setup/saves_audio", body)[0] for body in ({}, {"on": "yes"}, {"on": 1}, {"on": False, "x": 1})]
write = config._write
def full(path, settings): raise OSError("No space left on device")
config._write = full
out["full"] = ask(me, "POST", "/v1/setup/saves_audio", {"on": False})
out["kept"] = [status()["saves_audio"], config.get("record_audio")]
config._write = write
db.execute("UPDATE meetings SET record_on=NULL WHERE uuid=?", (one,))
out["earlier"] = view(me, one)[1]["saves_audio"]
out["unsigned"] = raw("POST", "/v1/setup/saves_audio", {"on": False})[0]
print(json.dumps(out))
""")
        self.assertLessEqual({"saved_audio", "past_meetings", "locale", "pauses"}, set(out["features"]))
        self.assertEqual(out["first"], False)
        self.assertEqual(out["set"], [200, {"saves_audio": True}])
        self.assertEqual(out["during"], [False, True, True])
        self.assertEqual(out["second"], True)
        self.assertEqual(out["bad"], [400] * 4)
        self.assertEqual(out["full"], [507, {"error": "not_saved"}])
        self.assertEqual(out["kept"], [True, True])
        self.assertIsNone(out["earlier"])
        self.assertEqual(out["unsigned"], 401)

    def test_showing_a_file_is_decks_own_doing_and_gives_nothing_away(self):
        out = self.run_copy("""
me = pair()
def reveal(uuid):
    return ask(me, "POST", f"/v1/meeting/{uuid}/reveal", {})
mine = start(me)
out = {"running": reveal(mine)}
say(mine, "kept words")
end(me, mine)
out["none"] = [reveal(mine), view(me, mine)[1]["has_audio"]]
elsewhere = pathlib.Path(tempfile.mkdtemp())
sound_file(mine, folder=elsewhere)                                   # not in the data folder: never
out["outside"] = [reveal(mine), view(me, mine)[1]["has_audio"]]
db.execute("DELETE FROM audio_segments")
path = sound_file(mine)
it.revealed = float("-inf")
seen = view(me, mine)[1]
out["there"] = [seen["has_audio"], reveal(mine),      # Windows may spell a folder two ways
                [pathlib.Path(s).resolve() for s in shown] == [path.resolve()]]
out["again"] = reveal(mine)
out["leaks"] = [str(config.DATA_DIR) in json.dumps(seen), path.name in json.dumps(seen)]
it.revealed = float("-inf")
door.show_in_finder = lambda path: False
out["failed"] = reveal(mine)
window.post("/api/meeting/start", json={"consent": True})           # the person's own meeting
theirs = db.query_one("SELECT uuid FROM meetings WHERE id=?", (pipeline.meeting_id,))["uuid"]
window.post("/api/meeting/end")
out["theirs"] = [reveal(theirs)[0], view(me, theirs)[0]]
print(json.dumps(out))
""")
        self.assertEqual(out["running"], [409, {"error": "not_yet"}])
        self.assertEqual(out["none"], [[409, {"error": "no_audio"}], False])
        self.assertEqual(out["outside"], [[409, {"error": "no_audio"}], False])
        self.assertEqual(out["there"], [True, [200, {"revealed": True}], True])
        self.assertEqual(out["again"], [429, {"error": "not_now"}])
        self.assertEqual(out["leaks"], [False, False])
        self.assertEqual(out["failed"], [500, {"error": "failed"}])
        self.assertEqual(out["theirs"], [404, 404])


class EarlierMeetingTests(Test105):
    def test_a_later_connection_of_the_plugins_copy_reads_what_the_plugin_started(self):
        out = self.run_copy("""
from_plugins_copy()
first = pair()
mine = meeting(first)
sound_file(mine)
window.post("/api/meeting/start", json={"consent": True})           # the person's own meeting
theirs = db.query_one("SELECT uuid FROM meetings WHERE id=?", (pipeline.meeting_id,))["uuid"]
say(theirs, "PRIVATE")
window.post("/api/meeting/end")
brought = db.insert("meetings", {"title": "brought in", "started_at": 1.0, "created_at": 1.0, "status": "done"})
brought = db.query_one("SELECT uuid FROM meetings WHERE id=?", (brought,))["uuid"]
second = pair()                                                     # installed again: the key is new
out = {"old key": view(first, mine)[0], "list": copy(second)}
code, got = view(second, mine)
out["view"] = [code, got["state"], got["complete"], [line["text"] for line in got["lines"]], got["has_audio"]]
out["others"] = [view(second, theirs)[0], view(second, brought)[0], view(second, "0" * 32)[0]]
out["act"] = [ask(second, "POST", f"/v1/meeting/{mine}/{what}", {})[0] for what in ("pause", "resume", "end")]
out["reveal"] = [ask(second, "POST", f"/v1/meeting/{mine}/reveal", {})[0],
                 ask(second, "POST", f"/v1/meeting/{theirs}/reveal", {})[0]]
out["status"] = ask(second, "GET", "/v1/status")[1]["meeting"]
out["unsigned"] = raw("GET", "/v1/meetings")[0]
out["query"] = ask(second, "GET", "/v1/meetings?all=1")[0]
ask(second, "POST", "/v1/disconnect", {})
out["left"] = [ask(second, "GET", "/v1/meetings")[0], view(second, mine)[0],
               ask(second, "POST", f"/v1/meeting/{mine}/reveal", {})[0]]
third = pair()
out["back"] = [m["id"] == mine for m in copy(third)["meetings"]]
window.post("/api/connector/disconnect")
it.open()
out["revoked"] = [ask(third, "GET", "/v1/meetings")[0], view(third, mine)[0]]
out["mine"] = mine
print(json.dumps(out))
""")
        mine = out["mine"]
        self.assertEqual(out["old key"], 401)
        listed = out["list"]
        self.assertEqual((listed["available"], listed["more"], [m["id"] for m in listed["meetings"]]), (True, False, [mine]))
        self.assertEqual(sorted(listed["meetings"][0]), ["duration", "id", "line_count", "started_at", "state", "title", "title_by"])
        self.assertEqual((listed["meetings"][0]["state"], listed["meetings"][0]["line_count"]), ("final", 1))
        self.assertEqual(out["view"], [200, "final", True, ["kept words"], True])
        self.assertEqual(out["others"], [404, 404, 404])
        self.assertEqual(out["act"], [404, 404, 404])
        self.assertEqual(out["reveal"], [200, 404])
        self.assertIsNone(out["status"])
        self.assertEqual((out["unsigned"], out["query"]), (401, 400))
        self.assertEqual(out["left"], [401, 401, 401])
        self.assertEqual(out["back"], [True])
        self.assertEqual(out["revoked"], [401, 401])

    def test_an_earlier_meeting_is_read_in_the_same_detail_as_it_was(self):
        # The card that lets the plugin in says so: "the same details".
        out = self.run_copy("""
from_plugins_copy()
first = pair()
uuid = start(first)
mid = number(uuid)
speaker = db.insert("speakers", {"name": "Sato", "created_at": 1})
line = say(uuid, "kept words", speaker)
db.execute("UPDATE utterances SET translation='translated words', lang='ja' WHERE id=?", (line,))
say(uuid, "own words", -1)
db.insert("interventions", {"meeting_id": mid, "utterance_id": line, "type": "RESPOND", "created_at": 2.0, "question": "q"})
end(first, uuid)
db.update("meetings", mid, {"title": "Planning", "summary": json.dumps([{"text": "summed up"}]),
                            "todos": json.dumps([{"text": "to do", "owner": "Sato"}]),
                            "decisions": json.dumps([{"text": "decided"}])})
then = view(first, uuid)[1]
second = pair()                                                     # installed again
print(json.dumps([then, view(second, uuid)[1]]))
""")
        then, later = out
        self.assertEqual(later, then)
        self.assertEqual(later["title_by"], "")  # a title put in by hand here; titles.py writes the others
        self.assertEqual((later["title"], later["duration"] is not None, later["started_at"] > 0), ("Planning", True, True))
        self.assertEqual([(l["speaker"], l["translation"]) for l in later["lines"]][0], ("Sato", "translated words"))
        self.assertEqual([a["type"] for a in later["alerts"]], ["RESPOND"])
        self.assertEqual([later[name][0]["text"] for name in ("summary", "todos", "decisions")],
                         ["summed up", "to do", "decided"])

    def test_a_meeting_says_who_gave_its_title(self):
        out = self.run_copy("""
from_plugins_copy()
me = pair()
uuid = meeting(me)
def said():
    listed = copy(me)["meetings"][0]
    seen = view(me, uuid)[1]
    return [listed["title_by"], seen["title_by"], listed["title"] == seen["title"]]
out = [said()]
window.post(f"/api/meeting/{number(uuid)}/rename", json={"title": "Planning"})
out.append(said())
print(json.dumps([out, "title_by" in ask(me, "GET", "/v1/status")[1]["features"]]))
""")
        said, flagged = out
        self.assertEqual(said[0][0], said[0][1])
        self.assertIn(said[0][0], ("", "auto"))  # no AI: by the time alone, or with the first words
        self.assertEqual((said[0][2], said[1], flagged), (True, ["user", "user", True], True))

    def test_an_installed_deban_shows_nothing_earlier_and_its_meetings_never_come_up(self):
        out = self.run_copy("""
from_elsewhere()                                    # the desktop app, which shares the data folder
first = pair()
desktop = meeting(first)
second = pair()
out = {"list": copy(second), "view": view(second, desktop)[0]}
from_plugins_copy()                                 # later, the plugin's own copy on the same data
out["copy"] = [copy(second)["meetings"], view(second, desktop)[0]]
third = pair()
own = meeting(third)
from_elsewhere()                                    # and the desktop app again
fourth = pair()
out["after"] = [copy(fourth), view(fourth, own)[0], view(fourth, desktop)[0]]
print(json.dumps(out))
""")
        nothing = {"available": False, "meetings": [], "more": False}
        self.assertEqual((out["list"], out["view"]), (nothing, 404))
        self.assertEqual(out["copy"], [[], 404])
        self.assertEqual(out["after"], [nothing, 404, 404])

    def test_a_meeting_still_going_is_not_handed_on_until_it_has_ended(self):
        out = self.run_copy("""
from_plugins_copy()
first = pair()
mine = start(first)
say(mine, "kept words")
second = pair()
out = {"going": [copy(second)["meetings"], view(second, mine)[0],
                 ask(second, "POST", f"/v1/meeting/{mine}/end", {})[0], pipeline.state]}
window.post("/api/meeting/end")
for _ in range(200):
    if copy(second)["meetings"] and mine not in it.watching:
        break
    time.sleep(0.05)
got = view(second, mine)[1]
out["ended"] = [[m["state"] for m in copy(second)["meetings"]], got["state"], got["complete"]]
print(json.dumps(out))
""")
        self.assertEqual(out["going"], [[], 404, 404, "recording"])
        self.assertEqual(out["ended"], [["final"], "final", True])

    def test_an_archive_brought_in_never_puts_a_meeting_on_the_list(self):
        out = self.run_copy("""
from app import exporter
from_plugins_copy()
me = pair()
mine = meeting(me)
archive = pathlib.Path(tempfile.mkdtemp()) / "a.zip"
exporter.export_archive(archive)
db.execute("DELETE FROM meetings")
exporter.import_archive(archive)
second = pair()
print(json.dumps([copy(second)["meetings"], view(second, mine)[0],
                  db.query_one("SELECT COUNT(*) c FROM meetings")["c"]]))
""")
        self.assertEqual(out, [[], 404, 1])


class LanguageTests(Test105):
    def test_the_plugins_copy_speaks_as_the_panel_does(self):
        out = self.run_copy("""
from_plugins_copy()
config.update({"ui_lang": "en", "src_lang": "en"})          # as its window would set them by itself
me = pair()
out = {"locale": ask(me, "POST", "/v1/locale", {"locale": "ja"})}
mine = start(me)
say(mine, "from the computer")
say(mine, "my own", speaker=-1)
def names(uuid):
    got = view(me, uuid)[1]
    return [got["title"].split()[0], [line["speaker"] for line in got["lines"]]]
out["ja"] = names(mine)
out["words"] = [localization.language(), shell.said_in(), config.unsure_label(), window.get("/api/status").json()["ui_lang"],
                window.get("/api/status").json()["plugin_lang"], window.get("/api/shell/status").json()["ui_lang"]]
ask(me, "POST", "/v1/locale", {"locale": "zh"})
out["switched"] = names(mine)                            # one name for the meeting, the labels as now
end(me, mine)
out["ended"] = names(mine)
config.update({"self_name": "Robin"})
out["named"] = names(mine)[1]
status, body = ask(me, "POST", "/v1/meeting/start", {"consent": True, "locale": "en"})
assert status == 200, body
two = ask(me, "GET", "/v1/request/" + body["request"])[1]["meeting"]
out["with start"] = view(me, two)[1]["title"].split()[0]
end(me, two)
out["after"] = names(mine)[0]                            # an ended meeting keeps its name
out["bad"] = [ask(me, "POST", "/v1/locale", body)[0] for body in ({}, {"locale": "fr"}, {"locale": "zh-Latn"}, {"locale": 1})]
out["kept"] = config.get("ui_lang")
print(json.dumps(out))
""")
        self.assertEqual(out["locale"], [200, {"applied": True}])
        self.assertEqual(out["ja"], ["会議", ["話者1", "自分"]])
        self.assertEqual(out["words"], ["ja", "ja", "話者不明", "ja", "ja", "ja"])
        self.assertEqual(out["switched"], ["会議", ["发言人1", "我"]])
        self.assertEqual(out["ended"], ["会議", ["发言人1", "我"]])
        self.assertEqual(out["named"], ["发言人1", "Robin"])
        self.assertEqual(out["with start"], "Meeting")
        self.assertEqual(out["after"], "会議")
        self.assertEqual(out["bad"], [400] * 4)
        self.assertEqual(out["kept"], "en")

    def test_a_panel_in_traditional_chinese_is_answered_in_it(self):
        out = self.run_copy("""
import datetime as dt
from_plugins_copy()
config.update({"ui_lang": "en", "src_lang": "zh"})
me = pair()
out = {"has": "locale_zh_hant" in ask(me, "GET", "/v1/status")[1]["features"]}
status, body = ask(me, "POST", "/v1/meeting/start", {"consent": True, "locale": "zh-Hant"})
assert status == 200, body
mine = ask(me, "GET", "/v1/request/" + body["request"])[1]["meeting"]
say(mine, "from the computer")
say(mine, "my own", speaker=-1)
got = view(me, mine)[1]
out["names"] = [got["title"].split()[0], [line["speaker"] for line in got["lines"]]]
out["words"] = [localization.language(), shell.said_in(), config.unsure_label(), window.get("/api/status").json()["plugin_lang"],
                pipeline._fallback_title(dt.datetime(2026, 12, 28), orphan=True).split()[0]]
end(me, mine)
out["others"] = []
for said in ("zh-TW", "zh-HK", "zh-MO", "zh-Hant-TW"):
    ask(me, "POST", "/v1/locale", {"locale": "en"})
    out["others"].append([ask(me, "POST", "/v1/locale", {"locale": said})[0], config.get("plugin_lang")])
print(json.dumps(out))
""")
        self.assertEqual(out["has"], True)
        self.assertEqual(out["names"], ["會議", ["發言人1", "我"]])
        self.assertEqual(out["words"], ["zh-Hant", "zh-Hant", "不確定是誰", "zh-Hant", "會議"])
        self.assertEqual(out["others"], [[200, "zh-Hant"]] * 4)

    def test_an_installed_deban_keeps_the_persons_language_whatever_is_said(self):
        out = self.run_copy("""
from_elsewhere()
config.update({"ui_lang": "ja", "src_lang": "ja"})
me = pair()
out = {"locale": ask(me, "POST", "/v1/locale", {"locale": "en"}), "stored": config.get("plugin_lang")}
status, body = ask(me, "POST", "/v1/meeting/start", {"consent": True, "locale": "zh"})
mine = ask(me, "GET", "/v1/request/" + body["request"])[1]["meeting"]
say(mine, "from the computer")
got = view(me, mine)[1]
out["names"] = [got["title"].split()[0], got["lines"][0]["speaker"], localization.language()]
end(me, mine)
config.update({"plugin_lang": "zh"})                   # left by the plugin's copy on the same data
out["left over"] = [localization.language(), shell.said_in(), window.get("/api/status").json()["plugin_lang"]]
print(json.dumps(out))
""")
        self.assertEqual(out["locale"], [200, {"applied": False}])
        self.assertEqual(out["stored"], "")
        self.assertEqual(out["names"], ["会議", "話者1", "ja"])
        self.assertEqual(out["left over"], ["ja", "ja", ""])

    def test_nobody_changes_the_windows_language_before_being_allowed(self):
        out = self.run_copy("""
from_plugins_copy()
store.stop_asking(); store.ask_again()
def ask_to_connect(locale, proof=None):
    it.quiet_until, it.waiting = 0, None
    secret = secrets.token_bytes(32)
    name, nonce = pair_file(secret, folder=pairs), secrets.token_hex(16)
    return raw("POST", "/v1/pair", {"nonce": nonce, "file": name, "locale": locale,
               "proof": proof or hm(secret, "deban-pair-client", name, nonce)})[0]
def answer(word):
    assert window.post(f"/api/connector/pair/{card()['id']}/{word}").status_code == 200
it.open()
out = [ask_to_connect("fr"), ask_to_connect("ja", proof="0" * 64), config.get("plugin_lang")]
out += [ask_to_connect("ja"), config.get("plugin_lang"), card() is not None]   # asked, not yet answered
answer("deny")
out += [config.get("plugin_lang")]
store.ask_again()
out += [ask_to_connect("ja"), config.get("plugin_lang")]
answer("approve")
out += [config.get("plugin_lang")]                      # allowed: the panel's from here on
print(json.dumps(out))
""")
        self.assertEqual(out, [400, 403, "", 200, "", True, "", 200, "", "ja"])


PRELUDE_HERE = None


def setUpModule():
    global PRELUDE_HERE
    from test_connector import PRELUDE
    PRELUDE_HERE = PRELUDE + SETUP + MORE


RELEASED = "ccb9b39"  # 1.0.4


def released_is_here():
    return subprocess.run(["git", "cat-file", "-e", RELEASED + "^{commit}"], cwd=ROOT, capture_output=True).returncode == 0


@unittest.skipUnless(released_is_here(), "the released version is not in this checkout")
class ReleasedDataTests(unittest.TestCase):
    """Data written by 1.0.4 opens here, and opens in 1.0.4 again afterwards."""

    def test_data_goes_up_and_comes_back(self):
        with tempfile.TemporaryDirectory() as d:
            old, data = pathlib.Path(d) / "released", pathlib.Path(d) / "data"
            old.mkdir()
            data.mkdir()
            packed = subprocess.run(["git", "archive", RELEASED, "app"], cwd=ROOT, capture_output=True, check=True).stdout
            subprocess.run(["tar", "-x", "-C", str(old)], input=packed, check=True)

            def released(code):
                return run(f"import sys; sys.path.insert(0, {str(old)!r})\nimport app\n"
                           f"assert app.__file__.startswith({str(old)!r}), app.__file__\n" + code, data)

            released("""
import json, time
from app import config, db
config.update({"ui_lang": "ja", "record_audio": True})
mid = db.insert("meetings", {"title": "before", "started_at": time.time(), "created_at": time.time(), "status": "done"})
db.insert("utterances", {"meeting_id": mid, "speaker_id": 0, "start_time": 1.0, "ts": time.time(), "text": "old words"})
print(json.dumps(True))
""")
            here = run("""
import json
from app import config, db, meetings
row = db.query_one("SELECT * FROM meetings")
from app.pipeline import pipeline
db.update("meetings", row["id"], {"pauses": '[{"at": 1, "from": 2, "to": null}]', "consent_copy": 1, "consent_verdict": "{}"})
config.update({"plugin_lang": "zh"})
print(json.dumps([row["title"], row["pauses"], row["consent_copy"], pipeline.pauses_of(row["id"], row),
                  config.get("record_audio"), db.user_version()]))
""", data)
            back = released("""
import json, time
from app import config, db, meetings
found = meetings.detail(db.query_one("SELECT id FROM meetings")["id"])
mid = db.insert("meetings", {"title": "after", "started_at": time.time(), "created_at": time.time(), "status": "done"})
config.update({"ui_lang": "en"})
print(json.dumps([found["meeting"]["title"], [u["text"] for u in found["utterances"]], config.get("ui_lang"),
                  db.query_one("SELECT COUNT(*) c FROM meetings")["c"]]))
""")
        self.assertEqual(here, ["before", "", None, [], True, 2])
        self.assertEqual(back, ["before", ["old words"], "en", 2])


if __name__ == "__main__":
    unittest.main()
