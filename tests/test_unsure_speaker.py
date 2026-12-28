"""Who said a line on the microphone, while the computer's sound is not known to be had:
it may be the other side coming out of the speakers, so it is not put down as the
person's. It is the unknown speaker, marked unsure, everywhere it is shown or read."""
import unittest

from test_sound_state import Case

# On the Mac the capture says whether the computer's sound is confirmed; the check says
# so in its place, with no pipe and no capture.
PRELUDE = r"""
import time
import app.pipeline as module
from app import consent, config, meetings
from app.speakers import SELF, UNSURE
pipeline._capture_says_whether_confirmed = lambda: True

def capture(word): pipeline.sound_note(pipeline.meeting_id, word)
def confirmed(yes=True):
    capture("check: confirmed=%d" % yes)
    time.sleep(0.02)
def mine(text):
    detector = pipeline.vads.pop("sys", None)        # this stand-in cannot say how much of a time was sound
    says(text, channel="mic", seconds=3.0)
    pipeline.vads["sys"] = detector
def theirs(text): says(text, channel="sys", seconds=3.0)
def rows():
    return [[r["text"], r["speaker_id"], r["unsure"]] for r in
            db.query("SELECT text, speaker_id, unsure FROM utterances WHERE meeting_id=? ORDER BY id", (pipeline.meeting_id,))]
"""


class UnsureLines(Case):
    def run_app(self, code, env=None):
        return super().run_app(PRELUDE + code, env)

    def test_until_the_computers_sound_is_confirmed_the_microphone_is_not_the_person(self):
        out = self.run_app("""
begin()
mine("これは最初の発言です")
theirs("相手側の発言になります")
confirmed()
time.sleep(0.02)
mine("確認できた後の発言です")
confirmed(False)                                     # found not to be received after all
mine("壊れている間の発言です")
confirmed()
mine("復旧してから予算の話をします")
print(json.dumps(rows()))
""")
        self.assertEqual(out, [["これは最初の発言です", 0, 1], ["相手側の発言になります", 0, 0],
                               ["確認できた後の発言です", -1, 0], ["壊れている間の発言です", 0, 1],
                               ["復旧してから予算の話をします", -1, 0]])     # and what came before stays as it was

    def test_a_line_that_began_before_the_confirmation_stays_unsure(self):
        out = self.run_app("""
begin()
began = datetime.datetime.now()
time.sleep(0.05)
confirmed()
pipeline.asr.transcribe = lambda audio, language=None: (pipeline.asr.__dict__.update(last_conf={"no_speech": 0.0, "logprob": 0.0}), ("確認より前に始まった発言", "ja"))[1]
pipeline.vads.pop("sys", None)
pipeline._process_segment(pipeline.meeting_id, "mic", began, chunk(0.1, 3.0))
print(json.dumps(rows()))
""")
        self.assertEqual(out, [["確認より前に始まった発言", 0, 1]])

    def test_what_the_capture_cannot_record_leaves_the_microphone_unsure(self):
        out = self.run_app("""
begin()
seen = []
for word in ("computer-denied", "computer-still-silent", "computer-lost", "computer-reconnecting"):
    confirmed()
    capture(word)
    time.sleep(0.02)
    mine(word + " のあとに話した内容です")
    seen.append(rows()[-1][2])
print(json.dumps(seen))
""")
        self.assertEqual(out, [1, 1, 1, 1])

    def test_where_the_capture_cannot_say_the_line_is_the_persons_as_before(self):
        out = self.run_app("""
pipeline._capture_says_whether_confirmed = lambda: False      # a browser, or Windows
begin()
mine("ブラウザで録った発言になります")
print(json.dumps(rows()))
""")
        self.assertEqual(out, [["ブラウザで録った発言になります", -1, 0]])

    def test_a_known_voice_is_the_person_and_nothing_is_learned_from_an_unsure_time(self):
        out = self.run_app("""
learned = []
pipeline.speaker_recognition_ready = True
consent.voiceprint_allowed = lambda: True
pipeline.speakers.embed = lambda audio: np.ones(8, dtype=np.float32)
pipeline.speakers.similarity_to_known = lambda emb: 0.1
pipeline.speakers.similarity_to_self = lambda emb: MINE
pipeline.speakers.learn_self = lambda emb, dur: learned.append(round(dur, 2))
pipeline.speakers.self_n = 99
begin()
MINE = 0.9
mine("声で本人とわかる発言です")
after_known = len(learned)
MINE = 0.4
mine("声では決められない発言です")
confirmed()
mine("確認後の本人の発言になります")
print(json.dumps([rows(), after_known, len(learned)]))
""")
        self.assertEqual(out, [[["声で本人とわかる発言です", -1, 0], ["声では決められない発言です", 0, 1],
                                ["確認後の本人の発言になります", -1, 0]], 0, 1])

    def test_it_is_said_to_be_unsure_wherever_it_is_named(self):
        out = self.run_app("""
config.update({"ui_lang": "zh"})
begin()
mine("拿不准是谁说的一句话")
theirs("对方说的一句话内容")
mid = pipeline.meeting_id
live = [pipeline.disp(e["spk"]) for e in pipeline.recent]
page = client.get(f"/api/meeting/{mid}").json()
labels = meetings.speaker_labels(mid)
export = client.get(f"/api/export/{mid}.md").text
print(json.dumps({"live": live, "flags": [[u["speaker_id"], u["unsure"]] for u in page["utterances"]],
                  "labels": sorted(labels.values()), "export": [l for l in export.splitlines() if l.startswith("**")]}))
""")
        self.assertEqual(out["live"], ["不确定是谁", "发言人1"])
        self.assertEqual(out["flags"], [[0, 1], [0, 0]])
        self.assertEqual(out["labels"], ["发言人1"])           # the unsure line makes no speaker of its own
        self.assertIn("不确定是谁", out["export"][0])
        self.assertIn("发言人1", out["export"][1])

    def test_the_summary_is_told_and_puts_nothing_of_it_on_the_person(self):
        out = self.run_app("""
config.update({"ui_lang": "ja", "self_name": "花子"})
begin()
mine("資料は私が金曜までに作ります")
theirs("では打ち合わせは水曜にしましょう")
confirmed()
mine("議事録は私が送ります")
mid = pipeline.meeting_id
theirs("よろしくお願いいたします")
ids = [r["id"] for r in db.query("SELECT id FROM utterances WHERE meeting_id=? ORDER BY id", (mid,))]
asked = []
def answer(system, user, **kw):
    asked.append(system + "\\n" + user)
    return {"summary": [], "decisions": [], "todos": [
        {"text": "資料を作る", "uid": ids[0], "owner": "花子"},
        {"text": "議事録を送る", "uid": ids[2], "owner": "花子"},
        {"text": "打ち合わせを設定する", "uid": ids[1], "owner": "田中"}]}
pipeline.llm.chat_json = answer
type(pipeline.llm).available = property(lambda self: True)
_, todos, _ = pipeline._final_summary(mid)
print(json.dumps({"owners": [t.get("owner") for t in todos], "asked": asked[0]}))
""")
        self.assertEqual(out["owners"], [None, "花子", "田中"])
        self.assertIn("話者不明: 資料は私が金曜までに作ります", out["asked"])
        self.assertIn("花子: 議事録は私が送ります", out["asked"])
        self.assertIn("Lines marked 話者不明", out["asked"])

    def test_splitting_an_unsure_line_leaves_both_halves_unsure(self):
        out = self.run_app("""
from app.events import bus
begin()
mine("これは分ける前の長い発言になります")
uid = db.query_one("SELECT id FROM utterances ORDER BY id DESC LIMIT 1")["id"]
q, _ = bus.subscribe()
client.post("/api/utterance/%d/split" % uid, json={"text1": "これは分ける前の", "text2": "長い発言になります", "speaker_id2": 0})
sent = []
while not q.empty():
    sent.append(q.get())
new = [e["new"] for e in sent if e["type"] == "utterance_split"][0]
made = db.query("SELECT * FROM meeting_anon_labels WHERE meeting_id=?", (pipeline.meeting_id,))
print(json.dumps([new.get("unsure"), new["name"], new["named"], rows(), len(made), config.unsure_label()]))
""")
        unsure, name, named, lines, made, label = out
        self.assertEqual((unsure, name, named, made), (True, label, False, 0))
        self.assertEqual(lines, [["これは分ける前の", 0, 1], ["長い発言になります", 0, 1]])

    def test_a_suggested_reply_is_told_that_an_unsure_line_is_not_the_users(self):
        out = self.run_app("""
def model(system, user, **kw):
    if kw.get("role") in ("opportunity", "answer"):     # an explanation in another language is asked for apart
        asked.append(system)
    return dict(answer)
pipeline.llm.chat_json = model
type(pipeline.llm).available = property(lambda self: True)
answer = {"type": "RESPOND", "confidence": 0.95, "question": "q", "reply_src": "はい。", "why": "w", "reply_kind": "opinion",
          "stance": "positive", "positive": {"src": "a"}, "neutral": {"src": "b"}, "negative": {"src": "c"}}
asked = []
begin()
mid = pipeline.meeting_id
def alert(tail, spk):
    asked.clear()
    pipeline.reasoning.reset_meeting()
    ev = pipeline.reasoning.evaluate(mid, 1, "金曜までに出せますか", spk, tail, [], lane="name")
    pipeline.reasoning.expand_stances(ev["iv_id"])
    return list(asked)
out = {}
for ui in ("ja", "zh", "zh-Hant", "en"):
    config.update({"ui_lang": ui})
    label = config.unsure_label()
    other = "#1 " + pipeline.disp(5) + ": よろしくお願いします"
    out[ui] = {"label": label,
               "tail": alert(["#2 " + label + ": 金曜までに出します", other], 5),
               "trigger": alert([other], UNSURE),
               "temporary": alert(["#-3 " + label + ": 金曜までに出します"], 5),
               "none": alert([other, "#4 " + pipeline.disp(5) + ": " + label + ": と書いてあります"], 5)}
print(json.dumps(out))
""")
        must = {"ja": "引き受けた・約束したことにはしないでください", "zh": "不能当成用户说的、答应的或承诺的",
                "zh-Hant": "不能當成使用者說的、答應的或承諾的", "en": "never as the user's words, agreement or promise"}
        for ui, got in out.items():
            for case in ("tail", "trigger", "temporary"):
                self.assertEqual(len(got[case]), 2, (ui, case))     # the alert, then the other attitudes
                for system in got[case]:
                    self.assertIn(must[ui], system, (ui, case))
                    self.assertIn(got["label"], system, (ui, case))
            for system in got["none"]:
                self.assertNotIn(must[ui], system, ui)

    def test_a_question_about_the_meeting_is_told_too(self):
        out = self.run_app("""
config.update({"ui_lang": "ja"})
asked = []
pipeline.llm.chat = lambda system, user, *a, **kw: (asked.append(system), "答え")[1]
type(pipeline.llm).available = property(lambda self: True)
begin()
mid = pipeline.meeting_id
confirmed()
time.sleep(0.02)
mine("私は議事録を送ります")
client.post(f"/api/meeting/{mid}/ask", json={"question": "何を約束しましたか"})
confirmed(False)
mine("金曜までに資料を出します")
client.post(f"/api/meeting/{mid}/ask", json={"question": "何を約束しましたか"})
print(json.dumps(asked))
""")
        self.assertNotIn("話者不明", out[0])
        self.assertIn("話者不明", out[1])
        self.assertIn("Never take them as what the user said, decided or promised", out[1])

    def test_no_memory_of_the_users_is_made_from_an_unsure_line(self):
        out = self.run_app("""
from app import memory
config.update({"ui_lang": "ja", "my_names": ["花子"]})
begin()
mine("花子さん、見積もりは金曜までにお願いします")
confirmed()
time.sleep(0.02)
mine("私が議事録を金曜までに送ります")
mid = pipeline.meeting_id
ids = [r["id"] for r in db.query("SELECT id FROM utterances WHERE meeting_id=? ORDER BY id", (mid,))]
read = []
class Model:
    available = True
    def chat_json(self, system, user, **kw):
        read.append(user)
        return {"facts": [{"uid": i, "kind": "commit", "text": "約束 %d" % i} for i in ids]}
memory.extract_from_meeting(mid, Model(), "Japanese", self_names=["花子"], todos=[
    {"text": "花子さんが見積もりを出す", "uid": ids[0]},
    {"text": "花子さんが会場を予約する", "uid": ids[1]}])
kept = [[r["utterance_id"] == ids[0], r["kind"]] for r in db.query("SELECT utterance_id, kind FROM my_facts ORDER BY id")]
print(json.dumps([kept, "見積もり" in read[0]]))
""")
        self.assertEqual(out, [[[False, "commit"], [False, "todo"]], False])


if __name__ == "__main__":
    unittest.main()
