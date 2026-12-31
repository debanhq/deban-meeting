"""A name given to a speaker who was not told apart stays in that meeting.

The requests are the ones the window makes (ui/src/components/speakerCalls.js, run
by Node.js) and the real service answers them. Meetings and names are made up.
"""
import json
import pathlib
import shutil
import tempfile
import unittest

from test_data_layer import run
from test_erase import PRELUDE

ROOT = pathlib.Path(__file__).resolve().parents[1]
LANGUAGES = ("ja", "zh", "zh-Hant", "en")
LABEL = {"ja": "話者1", "zh": "发言人1", "zh-Hant": "發言人1", "en": "Speaker 1"}

SETUP = r'''
import shutil, subprocess
from app import agent_mcp

# The window's own module; each request it makes is answered here by the service.
BRIDGE = """
import { createInterface } from 'node:readline'
import * as calls from './ui/src/components/speakerCalls.js'
const lines = createInterface({ input: process.stdin })[Symbol.asyncIterator]()
const post = async (path, body) => {
  console.log(JSON.stringify({ path, body }))
  return JSON.parse((await lines.next()).value)
}
const [name, sheet, what] = JSON.parse(process.argv[1])
await calls[name](post, sheet, what)
console.log(JSON.stringify({ end: true }))
process.exit(0)
"""

def window(function, sheet, what):
    node = subprocess.Popen([shutil.which("node"), "--input-type=module", "-e", BRIDGE, json.dumps([function, sheet, what])],
                            cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8")
    asked = []
    for line in node.stdout:
        message = json.loads(line)
        if "end" in message:
            break
        asked.append(message["path"])
        node.stdin.write(json.dumps(client.post("/api" + message["path"], json=message["body"]).json()) + "\n")
        node.stdin.flush()
    assert node.wait(30) == 0, asked
    return asked

def meeting(speaker):
    mid = client.post("/api/meeting/start", json={"consent": True}).json()["meeting_id"]
    say(mid, speaker, "来週の打ち合わせ")
    label = pipeline.disp(speaker)  # as when the line came up on screen
    db.insert("topics", {"meeting_id": mid, "start_ts": 1, "end_ts": 2, "title": label + " / topic", "points": "[]"})
    return mid

def shown(mid):
    """The name on the meeting's lines: on its page, in its export and to an agent."""
    detail = client.get(f"/api/meeting/{mid}").json()
    page = {detail["speaker_names"][str(u["speaker_id"])] for u in detail["utterances"]}
    text = client.get(f"/api/export/{mid}.md").text
    exported = {line.split("**: ")[0].split("] ")[1] for line in text.splitlines() if line.startswith("**[")}
    line = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": "get_transcript", "arguments": {"meeting_id": mid}}}).encode()
    answer = agent_mcp.answer(data, line)["result"]
    assert not answer["isError"], answer
    agent = {said["speaker"] for said in json.loads(answer["content"][0]["text"].split("\n")[-2])["lines"]}
    assert page == exported == agent and len(page) == 1, (page, exported, agent)
    return page.pop()

def found(name):
    return sorted(hit["meeting_id"] for hit in client.get("/api/search", params={"q": name}).json())

def roster(mid):
    r = client.get(f"/api/meeting/{mid}/roster").json()
    return {p["id"] for p in r["participants"]}, {a["id"]: a["has_voice"] for a in r["anons"]}

config.update({"agent_access": True})
'''

# The window takes a move of speaker 0 during a meeting; then a line it is unsure of is split.
UNSURE_LINE = SETUP + r"""
from app.events import bus
config.update({"ui_lang": "ja"})
mid = meeting(0)
unsure = db.insert("utterances", {"meeting_id": mid, "speaker_id": 0, "unsure": 1, "start_time": 2,
                                  "ts": time.time(), "text": "ABCD EFGH"})
heard, _ = bus.subscribe()
window("typeName", {"live": True, "meetingId": mid, "spk": 0, "named": False}, "Tanaka")
move = next(event for event in iter(heard.get_nowait, None) if event["type"] == "speaker_merge")
caption = json.loads(subprocess.run(
    [shutil.which("node"), "--input-type=module", "-e",
     "import { merged } from './ui/src/liveStatus.js'; const [line, ev] = JSON.parse(process.argv[1]);"
     "console.log(JSON.stringify(merged(line, ev)))", json.dumps([{"uid": unsure, "spk": 0, "unsure": True}, move])],
    cwd=ROOT, capture_output=True, encoding="utf-8", check=True).stdout)
client.post(f"/api/utterance/{unsure}/split", json={"text1": "ABCD", "text2": "EFGH", "speaker_id2": caption["spk"]})
print(json.dumps([[r["speaker_id"], r["unsure"]] for r in db.query("SELECT * FROM utterances WHERE id>=? ORDER BY id", (unsure,))]))
"""

# The name typed is that of somebody already under People.
KNOWN_NAME = SETUP + r"""
config.update({"ui_lang": "ja"})
client.post("/api/speakers", json={"name": "Tanaka"})
earlier = meeting(0); finish()
mid = meeting(0); finish()
window("typeName", {"live": False, "meetingId": mid, "spk": 0, "named": False}, "Tanaka")
print(json.dumps([shown(mid), shown(earlier), [r["name"] for r in db.query("SELECT name FROM speakers")]]))
"""

# A backup of a data folder in which 1.0.6 had put a name on speaker 0.
NAMED_BACKED_UP = SETUP + r"""
config.update({"ui_lang": "ja"})
for _ in range(2):
    meeting(0); finish()
db.insert("speakers", {"id": 0, "name": "Sato", "created_at": db.now()})
(data.parent / "backup.deban").write_bytes(client.get("/api/export").content)
print("null")
"""
NAMED_BROUGHT_IN = SETUP + r"""
config.update({"ui_lang": "ja"})
with open(data.parent / "backup.deban", "rb") as handle:
    client.post("/api/import", files={"file": ("backup.deban", handle)})
brought = [shown(m["id"]) for m in client.get("/api/history").json()]
new = meeting(0); finish()
print(json.dumps([brought, shown(new), db.query("SELECT 1 x FROM speakers WHERE id=0")]))
"""

# One meeting from before and the one in which the name is given, for every way of giving it.
MATRIX = SETUP + r'''
out, number = [], 0
for lang in LANGUAGES:
    for voice in (False, True):
        config.update({"ui_lang": lang})
        consent.set_voiceprint(voice)
        for live in (False, True):
            for way in ("typeName", "pickKnown"):
                for who in (("nobody", "a voice") if voice else ("nobody",)):
                    number += 1
                    name = f"Guest{number:02d}"
                    speaker = 0
                    if who == "a voice":  # told apart by speaker recognition, not yet named
                        vector = np.zeros(128); vector[number % 128] = 1.0
                        speaker = db.insert("speakers", {"embedding": vector.tobytes(), "count": 1, "created_at": db.now()})
                        pipeline.speakers.reload()
                    earlier = meeting(speaker); finish()
                    mid = meeting(speaker)
                    if not live:
                        finish()
                    named, anonymous = roster(mid)
                    member = None
                    if way == "pickKnown":
                        member = client.post("/api/speakers", json={"name": name}).json()
                    sheet = {"live": live, "meetingId": mid, "spk": speaker, "named": speaker in named,
                             "voiced": anonymous.get(speaker, False)}
                    asked = window(way, sheet, member if way == "pickKnown" else name)
                    if live:
                        finish()
                    person = [p for p in client.get("/api/speakers").json() if p["name"] == name]
                    listed = {m["id"]: m["participants"] for m in client.get("/api/history").json()}
                    out.append({"case": [lang, voice, live, way, who], "listed_as_unnamed": speaker in anonymous and speaker not in named,
                                "asked": asked, "here": shown(mid), "earlier": shown(earlier), "name": name,
                                "found": found(name), "mid": mid, "earlier_id": earlier,
                                "in_list": [listed[mid], listed[earlier]],
                                "voice_kept": bool(person and person[0]["has_voice"]),
                                "topic": db.query_one("SELECT title FROM topics WHERE meeting_id=?", (mid,))["title"]})
print(json.dumps({"cases": out, "row0": db.query("SELECT name FROM speakers WHERE id=0")}))
'''

DIRECT = SETUP + r'''
config.update({"ui_lang": "ja"})
earlier = meeting(0); finish()
mid = meeting(0)
member = client.post("/api/speakers", json={"name": "Tanaka"}).json()
refused = [client.post("/api/speaker/0/rename", json={"name": "Tanaka"}).json(),
           client.post("/api/speaker/0/rename", json={"name": "Suzuki"}).json(),
           client.post(f"/api/speaker/{member['id']}/bind", json={"from_spk": 0}).json()]
client.post("/api/meeting/spk_suggest", json={"spk": 0, "member": member["id"], "accept": True})
finish()
print(json.dumps({"refused": refused, "lines": [r["speaker_id"] for r in db.query("SELECT speaker_id FROM utterances")],
                  "names": [r["name"] for r in db.query("SELECT name FROM speakers ORDER BY id")]}))
'''

# A data folder as 1.0.6 leaves it after a name was given to "話者1": the name is on
# speaker 0, and so on every meeting with such lines. One of them is in Recently deleted.
AS_LEFT = SETUP + r"""
config.update({"ui_lang": "ja"})
ids = {}
for key in ("given_here", "shows_it_too", "deleted"):
    ids[key] = meeting(0); finish()
db.insert("utterances", {"meeting_id": ids["shows_it_too"], "speaker_id": 0, "unsure": 1, "start_time": 2,
                         "ts": time.time(), "text": "誰かの声"})
db.insert("speakers", {"id": 0, "name": "Sato", "note": "営業", "created_at": db.now()})
for key in ("given_here", "deleted"):  # what is remembered about a meeting names who was there by number
    db.insert("my_facts", {"meeting_id": ids[key], "text": key, "people": "[0]", "created_at": time.time()})
client.delete(f"/api/meeting/{ids['deleted']}")
print(json.dumps(ids))
"""

UPGRADED = SETUP + r"""
from app import memory
ids = IDS
config.update({"ui_lang": "ja"})
def lines(mid):
    return {shown_line["speaker_id"] for shown_line in client.get(f"/api/meeting/{mid}").json()["utterances"]
            if not shown_line["unsure"]}
def sure(mid):
    detail = client.get(f"/api/meeting/{mid}").json()
    return sorted({detail["speaker_names"][str(u["speaker_id"])] for u in detail["utterances"] if not u["unsure"]})

out = {"old": [sure(ids["given_here"]), sure(ids["shows_it_too"])],
       "rows": [[r["id"] == 0, r["name"], r["note"]] for r in db.query("SELECT * FROM speakers WHERE name != ''")],
       "unsure": [r["speaker_id"] for r in db.query("SELECT speaker_id FROM utterances WHERE unsure=1")]}
for item in client.get("/api/trash").json():
    client.post(f"/api/trash/{item['id']}/restore")
out["restored"] = sure(ids["deleted"])
out["remembered"] = sorted([f["text"], f["people_names"]] for f in memory.list_facts())

new = {}
for lang in LANGUAGES:  # recorded after the upgrade, in every interface language
    config.update({"ui_lang": lang})
    mid = meeting(0); finish()
    listed = {m["id"]: m["participants"] for m in client.get("/api/history").json()}
    new[lang] = [shown(mid), listed[mid], mid in found("Sato"), mid]
out["new"] = {lang: entry[:3] for lang, entry in new.items()}

# Put right by hand, meeting by meeting: typed in one, picked in another.
config.update({"ui_lang": "ja"})
for key, way, what in (("given_here", "typeName", "Ito"),
                       ("deleted", "changeTo", client.post("/api/speakers", json={"name": "Abe"}).json())):
    mid = ids[key]
    speaker = lines(mid).pop()
    named, _ = roster(mid)
    assert speaker in named  # the sheet then asks to type a name, or to change to somebody
    sheet = {"live": False, "meetingId": mid, "spk": speaker, "named": True}
    window(way, sheet, what["id"] if way == "changeTo" else what)
out["put_right"] = [shown(ids[key]) for key in ("given_here", "deleted")] + [sure(ids["shows_it_too"])]
out["untouched_new"] = [shown(new[lang][3]) for lang in ("ja",)]
# And a name given to the new meeting's speaker stays there.
window("typeName", {"live": False, "meetingId": new["ja"][3], "spk": 0, "named": False}, "Ueda")
out["after_naming_new"] = [shown(new["ja"][3]), shown(new["en"][3]), sure(ids["shows_it_too"])]
print(json.dumps(out))
"""

# The person was deleted under People before the upgrade, and restored after it.
DELETED_PERSON = AS_LEFT.replace('client.delete(f"/api/meeting/{ids[\'deleted\']}")', 'client.delete("/api/speaker/0")')
RESTORED = SETUP + r"""
ids = IDS
config.update({"ui_lang": "ja"})
def sure(mid):
    detail = client.get(f"/api/meeting/{mid}").json()
    return sorted({detail["speaker_names"][str(u["speaker_id"])] for u in detail["utterances"] if not u["unsure"]})
before = sure(ids["given_here"])
new = meeting(0); finish()
for item in client.get("/api/trash").json():
    client.post(f"/api/trash/{item['id']}/restore")
later = meeting(0); finish()
print(json.dumps([before, sure(ids["given_here"]), shown(new), shown(later), db.query("SELECT 1 x FROM speakers WHERE id=0")]))
"""

# A backup taken from one computer and brought into another.
BACKED_UP = SETUP + r"""
config.update({"ui_lang": "ja"})
ids = []
for _ in range(2):
    ids.append(meeting(0)); finish()
(data.parent / "backup.deban").write_bytes(client.get("/api/export").content)
print(json.dumps(ids))
"""
BROUGHT_IN = SETUP + r"""
config.update({"ui_lang": "ja"})
with open(data.parent / "backup.deban", "rb") as handle:
    client.post("/api/import", files={"file": ("backup.deban", handle)})
first, second = [m["id"] for m in client.get("/api/history").json()]
numbers = [next(iter(roster(mid)[1])) for mid in (first, second)]
window("typeName", {"live": False, "meetingId": first, "spk": numbers[0], "named": False, "voiced": False}, "Kato")
print(json.dumps([numbers[0] == numbers[1] != 0, shown(first), shown(second)]))
"""


@unittest.skipUnless(shutil.which("node"), "Node.js is required")
class NamingSpeakerTests(unittest.TestCase):
    def run_app(self, code, folder=None):
        """One run of the app on `folder`, or on a new one: another run is another start."""
        head = f"ROOT = {str(ROOT)!r}\nLANGUAGES = {LANGUAGES!r}\n"
        with tempfile.TemporaryDirectory() as new:
            return run(PRELUDE + head + code, pathlib.Path(folder or new))

    def test_every_language_with_and_without_speaker_recognition_during_and_after(self):
        out = self.run_app(MATRIX)
        self.assertEqual(len(out["cases"]), 4 * (2 * 2 * 1 + 2 * 2 * 2))
        self.assertEqual(out["row0"], [])
        for case in out["cases"]:
            lang, voice, live, way, who = case["case"]
            with self.subTest(lang=lang, voiceprints=voice, during=live, way=way, who=who):
                self.assertTrue(case["listed_as_unnamed"])
                self.assertEqual(case["here"], case["name"])
                self.assertIn(case["name"], case["topic"])
                label = case["earlier"]
                if who == "nobody":
                    self.assertEqual(label, LABEL[lang])
                    self.assertEqual(case["found"], [case["mid"]])
                    self.assertEqual(case["in_list"], [[case["name"]], []])
                    self.assertFalse([path for path in case["asked"] if "/rename" in path or "/bind" in path])
                elif way == "typeName" or live:  # their voice is remembered, as before
                    self.assertEqual(label, case["name"])
                    self.assertEqual(case["found"], sorted([case["earlier_id"], case["mid"]]))
                    self.assertTrue(case["voice_kept"])
                else:  # picked afterwards: this meeting, and the voice goes to the person
                    self.assertNotEqual(label, case["name"])
                    self.assertTrue(case["voice_kept"])

    def test_the_service_refuses_to_name_or_move_speaker_0_everywhere(self):
        out = self.run_app(DIRECT)
        self.assertTrue(all("error" in answer for answer in out["refused"]), out["refused"])
        self.assertEqual(out["lines"], [0, 0])
        self.assertEqual(out["names"], ["Tanaka"])

    def test_a_line_the_service_is_unsure_of_is_not_moved_with_speaker_0(self):
        self.assertEqual(self.run_app(UNSURE_LINE), [[0, 1], [0, 1]])
        self.assertIn("merged(x, ev)", (ROOT / "ui/src/App.jsx").read_text(encoding="utf-8"))

    def test_typing_the_name_of_somebody_known_changes_that_meeting_only(self):
        self.assertEqual(self.run_app(KNOWN_NAME), ["Tanaka", "話者1", ["Tanaka"]])

    def upgraded(self, left, then):
        with tempfile.TemporaryDirectory() as folder:
            data = pathlib.Path(folder) / "data"
            ids = self.run_app(left, data)
            return self.run_app(f"IDS = {ids!r}\n" + then, data)

    def test_after_upgrading_old_meetings_read_as_before_and_new_ones_do_not_get_the_name(self):
        out = self.upgraded(AS_LEFT, UPGRADED)
        self.assertEqual(out["old"], [["Sato"], ["Sato"]])
        self.assertEqual(out["restored"], ["Sato"])
        self.assertEqual(out["remembered"], [["deleted", ["Sato"]], ["given_here", ["Sato"]]])
        self.assertEqual(out["rows"], [[False, "Sato", "営業"]])
        self.assertEqual(out["unsure"], [0])
        for lang, entry in out["new"].items():
            with self.subTest(lang=lang):
                self.assertEqual(entry, [LABEL[lang], [], False])
        self.assertEqual(out["put_right"], ["Ito", "Abe", ["Sato"]])
        self.assertEqual(out["untouched_new"], [LABEL["ja"]])
        self.assertEqual(out["after_naming_new"], ["Ueda", LABEL["ja"], ["Sato"]])

    def test_a_person_deleted_before_the_upgrade_and_restored_after_it(self):
        before, restored, new, later, row0 = self.upgraded(DELETED_PERSON, RESTORED)
        self.assertEqual((before, restored), (["話者1"], ["Sato"]))
        self.assertEqual((new, later, row0), ("話者1", "話者1", []))

    def brought_into_another(self, there, here):
        """What `here` finds after taking in the backup that `there` made, on another computer."""
        with tempfile.TemporaryDirectory() as folder:
            self.run_app(there, pathlib.Path(folder) / "data")
            other = pathlib.Path(folder) / "other"
            other.mkdir()
            shutil.copy(pathlib.Path(folder) / "backup.deban", other / "backup.deban")
            return self.run_app(here, other / "data")

    def test_a_backup_with_a_name_on_speaker_0_does_not_put_it_back(self):
        out = self.brought_into_another(NAMED_BACKED_UP, NAMED_BROUGHT_IN)
        self.assertEqual(out, [["Sato", "Sato"], "話者1", []])

    def test_a_backup_brought_in_does_not_tie_its_meetings_together(self):
        out = self.brought_into_another(BACKED_UP, BROUGHT_IN)
        # The backup brings one number for the unidentified speakers of both meetings.
        self.assertEqual(out, [True, "Kato", "話者1"])


if __name__ == "__main__":
    unittest.main()
