"""Meeting titles and who gave them (meetings.title_by), and a search confined to days.

Every case runs in its own process against a temporary data directory; the AI
provider is a stub and every word is made up.
"""
import pathlib
import tempfile
import unittest

from test_data_layer import run

# Meetings that are started and ended as the window does, with the lines put in directly.
FLOW = """
import datetime, json, re, threading, time
import httpx
from fastapi.testclient import TestClient
from app import access, config, consent, db, meetings, titles
from app.llm import _connection
from app.server import app, pipeline

asked = []
ai = {"title": "下季度预算和招聘", "status": 200, "during": None}
def provider(request):
    body = json.loads(request.content)
    system, user = body["messages"][0]["content"], body["messages"][-1]["content"]
    if "=== Transcript ===" not in user:
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})
    asked.append((system, user))
    if ai["during"]:
        ai["during"]()
    if ai["status"] != 200:
        return httpx.Response(ai["status"], json={"error": "no"})
    content = {"summary": [{"text": "预算周五定"}], "decisions": [], "todos": [], "title": ai["title"]}
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(content, ensure_ascii=False)}}]})

config.update({"src_lang": "zh", "ui_lang": "zh", "translate_default": False})
consent.acknowledge_ai("openai")
consent.set_voiceprint(False)
consent.set_recording_notice(False)
pipeline.llm._client = httpx.Client(transport=httpx.MockTransport(provider))
pipeline.llm.connection = _connection({"provider": "openai", "model": "m", "api_key": "fixture-key"})
pipeline.llm._valid = True
pipeline.ready = True
pipeline.asr.engine = object()
client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"Authorization": "Bearer " + access.token()})

def drain():  # no speech is recognised here: the end of a meeting's sound is all there is to hand on
    while True:
        item = pipeline.transcribe_q.get()
        if item[0] is None:
            item[3].set()
threading.Thread(target=drain, daemon=True).start()

LINES = ["大家好。", "嗯，那我们开始吧。", "下季度的预算还没定下来，需要周五之前确认。", "招聘的事情下周再说。"]

def lines(mid, said=LINES):
    for i, text in enumerate(said):
        db.insert("utterances", {"meeting_id": mid, "speaker_id": 0, "start_time": float(i + 1),
                                 "end_time": i + 2.0, "ts": time.time(), "text": text})

def wait(mids):
    for _ in range(400):
        if not any(m in mids for m in (pipeline.archiving_ids | pipeline.summarizing)):
            return
        time.sleep(0.05)
    raise AssertionError("still working")

def start(said=LINES):
    mid = client.post("/api/meeting/start", json={"consent": True, "record": False}).json()["meeting_id"]
    lines(mid, said)
    return mid

def end(mid):
    client.post("/api/meeting/end")
    wait([mid])
    return row(mid)

def meet(said=LINES):
    return end(start(said))

def row(mid):
    r = db.query_one("SELECT title, title_by, status FROM meetings WHERE id=?", (mid,))
    return [re.sub(r"^\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}", "T", r["title"]), r["title_by"]]

def rename(mid, title):
    return client.post(f"/api/meeting/{mid}/rename", json={"title": title})

def stored(title, by="", when=1000.0, status="done", said=()):
    mid = db.insert("meetings", {"title": title, "title_by": by, "started_at": when, "created_at": when, "status": status})
    lines(mid, said)
    return mid
"""


class Case(unittest.TestCase):
    def run_app(self, code):
        with tempfile.TemporaryDirectory() as data_dir:
            return run(FLOW + code, pathlib.Path(data_dir))


class TitleTests(Case):
    def test_the_first_words_pass_over_greetings(self):
        out = self.run_app("""
print(json.dumps([titles.first_words(said) for said in (
    LINES,
    ["大家好，今天讨论一下发布日期。"],
    ["はい。", "えっと、それでは始めましょう。", "来期の採用計画について相談させてください。"],
    ["Hi everyone.", "Okay, let's get started.", "The pricing page needs another pass before Friday, I think."],
    ["好的。", "ok", "字幕by某某某某某某某某", "嗯嗯"],
    [], [None, ""])], ensure_ascii=False))
""")
        self.assertEqual(out, ["下季度的预算还没定下来，需要…", "今天讨论一下发布日期", "来期の採用計画について相談さ…",
                               "The pricing page needs…", "", "", ""])

    def test_a_title_from_the_ai_that_says_nothing_is_not_taken(self):
        out = self.run_app("""
print(json.dumps([titles.from_ai(t) for t in ("《下季度预算》", " 发布日期。 ", "会议纪要", "会議の議事録", "Meeting summary",
                  "", None, "预算" * 40)], ensure_ascii=False))
""")
        self.assertEqual(out[:7], ["下季度预算", "发布日期", "", "", "", "", ""])
        self.assertEqual(len(out[7]), 40)

    def test_the_ai_title_comes_with_the_summary_and_no_other_request(self):
        out = self.run_app("""
got = meet()
system, user = asked[0]
print(json.dumps([got, len(asked), "title" in system and "Chinese" in system,
                  user.split("\\n")[0], all(line in user for line in LINES)], ensure_ascii=False))
""")
        self.assertEqual(out, [["下季度预算和招聘", "ai"], 1, True, "=== Transcript ===", True])

    def test_without_a_title_from_the_ai_the_time_and_first_words_are_it(self):
        out = self.run_app("""
ai["status"] = 400
failed = meet()
ai["status"], ai["title"] = 200, "会议纪要"
generic = meet()
ai["title"] = 5
odd = meet()
short = meet(LINES[:3][1:])                 # too few lines for a summary
quiet = meet(["大家好。", "好的。"])        # nothing said to name it by
pipeline.llm.connection = None
none = meet()
print(json.dumps([failed, generic, odd, short, quiet[1], quiet[0].startswith("会议 "), none], ensure_ascii=False))
""")
        words = ["T 下季度的预算还没定下来，需要…", "auto"]
        self.assertEqual(out, [words, words, words, words, "", True, words])

    def test_a_name_given_while_the_summary_is_made_stays(self):
        out = self.run_app("""
mid = start()
ai["during"] = lambda: rename(mid, "我起的名字")
print(json.dumps([end(mid), len(asked)], ensure_ascii=False))
""")
        self.assertEqual(out, [["我起的名字", "user"], 1])

    def test_only_a_changed_title_is_the_persons(self):
        out = self.run_app("""
mid = start()
shown = pipeline.live_title()
rename(mid, shown); rename(mid, "  "); first = db.query_one("SELECT title, title_by FROM meetings WHERE id=?", (mid,))
ended = end(mid)
title = db.query_one("SELECT title FROM meetings WHERE id=?", (mid,))["title"]
rename(mid, title); unchanged = row(mid)
rename(mid, "改过的"); changed = row(mid)
long = stored("长" * 60, "auto")
rename(long, "长" * 60)
print(json.dumps([[first["title"], first["title_by"]], unchanged, changed,
                  [len(row(long)[0]), row(long)[1]]], ensure_ascii=False))
""")
        self.assertEqual(out, [["", ""], ["下季度预算和招聘", "ai"], ["改过的", "user"], [60, "auto"]])

    def test_making_the_summary_again_leaves_an_earlier_versions_meeting_as_it_was(self):
        out = self.run_app("""
old = stored("会议 2026-01-05 10:00", said=LINES)
fell_back = stored("2026-01-06 10:00 下季度的预算", "auto", said=LINES)
named = stored("我的名字", "user", said=LINES)
for mid in (old, fell_back, named):
    assert pipeline.retry_summary(mid) == ""
    wait([mid])
print(json.dumps([row(old), row(fell_back), row(named)], ensure_ascii=False))
""")
        self.assertEqual(out, [["会议 2026-01-05 10:00", ""], ["下季度预算和招聘", "ai"], ["我的名字", "user"]])

    def test_a_meeting_left_open_is_named_at_the_next_start(self):
        out = self.run_app("""
cut = stored("", status="live", said=LINES)
mine = stored("我的名字", "user", status="live", said=LINES)
orphans = []
pipeline._close_left_open(orphans)
before = [row(cut), row(mine)]
pipeline._recover_orphans(orphans)
print(json.dumps([before, row(cut), row(mine)], ensure_ascii=False))
""")
        self.assertEqual(out, [[["T 下季度的预算还没定下来，需要… (未正常结束)", "auto"], ["我的名字", "user"]],
                               ["下季度预算和招聘", "ai"], ["我的名字", "user"]])

    def test_names_from_an_earlier_version_are_the_persons(self):
        out = self.run_app("""
made = [stored(t) for t in ("会议 2026-01-05 10:00", "會議 2026-01-05 10:00 (未正常結束)", "会議 2026-01-05 10:00（正常終了せず）",
                            "Meeting 2026-01-05 10:00 (not closed properly)", "", "Meeting with Ann", "会议 2026-01-05 10:00 预算")]
db.mark_named_titles()
print(json.dumps([row(m)[1] for m in made]))
""")
        self.assertEqual(out, ["", "", "", "", "", "user", "user"])

    def test_a_meeting_brought_back_from_an_earlier_version_keeps_its_name_as_the_persons(self):
        out = self.run_app("""
from app import exporter, trash
import pathlib, tempfile
archive = pathlib.Path(tempfile.mkdtemp()) / "a.zip"
mine = stored("周会", said=LINES)          # named before titles said who by
exporter.export_archive(archive)
trash.trash_meeting(mine)
item = db.query_one("SELECT id, payload FROM trash")
old = json.loads(item["payload"]); old["meetings"][0].pop("title_by")
db.execute("UPDATE trash SET payload=? WHERE id=?", (json.dumps(old), item["id"]))
trash.restore(item["id"])
restored = row(mine)
db.execute("DELETE FROM meetings")
exporter.import_archive(archive)
brought = db.query_one("SELECT title, title_by FROM meetings")
print(json.dumps([restored, [brought["title"], brought["title_by"]]], ensure_ascii=False))
""")
        self.assertEqual(out, [["周会", "user"], ["周会", "user"]])

    def test_only_a_meeting_titled_by_its_time_shows_what_it_began_with(self):
        out = self.run_app("""
plain = stored("会议 2026-01-05 10:00", when=4.0, said=LINES)
empty = stored("会议 2026-01-04 10:00", when=3.0)
auto = stored("2026-01-03 10:00 预算", "auto", when=2.0, said=LINES)
mine = stored("会议 2026-01-02 10:00", "user", when=1.0, said=LINES)
print(json.dumps([[m.get("opening"), m["title_by"]] for m in client.get("/api/history").json()], ensure_ascii=False))
""")
        self.assertEqual(out, [["下季度的预算还没定下来，需要…", ""], ["", ""], [None, "auto"], [None, "user"]])

    def test_a_meeting_of_greetings_alone_is_shown_by_the_first(self):
        out = self.run_app("""
mid = stored("会议 2026-01-05 10:00", said=["大家好。", "好的。"])
shown = client.get("/api/history").json()[0]["opening"], client.get(f"/api/meeting/{mid}").json()["meeting"]["opening"]
print(json.dumps([*shown, client.get("/api/search", params={"q": "大家好"}).json()[0]["opening"], titles.opening(mid)], ensure_ascii=False))
""")
        self.assertEqual(out, ["大家好", "大家好", "大家好", ""])


class SearchWithinDaysTests(Case):
    def test_every_part_of_the_search_is_confined_before_its_limit(self):
        out = self.run_app("""
ann = db.insert("speakers", {"name": "安娜预算组", "created_at": 1})
day = 86400.0
wanted = stored("预算组例会", when=day, said=["下季度的预算组安排"])
by_person = stored("例会", when=day + 10)
db.insert("meeting_participants", {"meeting_id": by_person, "speaker_id": ann})
by_line = stored("周会", when=day + 20, said=["预算组的排期"])
# More newer matches than any of the three parts keeps.
for n in range(45):
    other = stored("预算组复盘", when=10 * day + n, said=["预算组又开会了"])
    db.insert("meeting_participants", {"meeting_id": other, "speaker_id": ann})
found = lambda q, **within: sorted({h["meeting_id"] for h in client.get("/api/search", params={"q": q, **within}).json()})
mine = [wanted, by_person, by_line]
within = {"from": day, "to": 2 * day}
print(json.dumps([found("预算组", **within) == mine, sorted(set(found("预算组")) & set(mine)),
                  found("预算组的", **within) == [by_line], found("预算", **within) == mine,
                  found("预算组", **{"from": 2 * day, "to": 3 * day})]))
""")
        self.assertEqual(out, [True, [], True, True, []])


if __name__ == "__main__":
    unittest.main()
