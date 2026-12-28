"""The selected documents are found by what is said, in Japanese, Chinese and English.

Every case runs in its own process against a temporary data directory, with
made-up documents (tests/retrieval_fixtures.py). Nothing is sent anywhere.
"""
import pathlib
import tempfile
import unittest

from test_data_layer import run

SEED = """
import json, sys
sys.path.insert(0, "tests")
from app import db
from app.context import files, rank
import retrieval_fixtures as fx

def meeting(docs, priority=None):
    mid = db.insert("meetings", {"started_at": 1, "created_at": 1})
    ids = {}
    for name, text in docs.items():
        ids[name] = files.add_text(name, text)["id"]
        db.insert("meeting_contexts", {"meeting_id": mid, "context_id": ids[name],
                                       "priority": (priority or {}).get(name, 1)})
    return mid, ids
"""


class RetrievalTests(unittest.TestCase):
    def run_app(self, code):
        with tempfile.TemporaryDirectory() as data_dir:
            return run(SEED + code, pathlib.Path(data_dir))

    def test_each_question_finds_its_fact(self):
        out = self.run_app("""
missed, long, strayed = [], [], []
for lang in ("ja", "zh", "en"):
    mid, _ = meeting({f"{lang} {n}": t for n, t in fx.documents(lang).items()})
    stored = [r["text"] for r in db.query("SELECT text FROM context_chunks")]
    for asked, fact in fx.ASKED[lang]:
        got = files.retrieve(asked, meeting_id=mid)
        # The first excerpt is the one that answers, and the card quotes it.
        if not got or fact not in got[0]["text"]:
            missed.append(asked)
        long += [asked for r in got if len(r["text"]) > 400 or len(r["snippet"]) > 120]
        strayed += [asked for r in got for part in (r["text"], r["snippet"]) if not any(part in c for c in stored)]
print(json.dumps({"missed": missed, "long": long, "strayed": strayed}))
""")
        self.assertEqual(out, {"missed": [], "long": [], "strayed": []})

    def test_small_talk_sends_nothing_in_japanese_and_chinese(self):
        out = self.run_app("""
got = {}
for lang in ("ja", "zh"):
    mid, _ = meeting({f"{lang} {n}": t for n, t in fx.documents(lang).items()})
    for said in fx.UNRELATED[lang]:
        got[said] = len(files.retrieve(said, meeting_id=mid))
print(json.dumps(got))
""")
        self.assertEqual(set(out.values()), {0})

    def test_a_fact_past_the_first_400_characters_reaches_the_request(self):
        out = self.run_app("""
from app.server import pipeline
mid, _ = meeting({n: t for n, t in fx.documents("ja").items()})
holder = db.query_one("SELECT text FROM context_chunks WHERE text LIKE '%480万円%'")["text"]
prompt = pipeline.reasoning.build_user_prompt(mid, "広告の予算はいくらになりますか。", 0, [], [])
materials = prompt.split("=== Relevant materials")[1].split("\\n===")[0]
card = pipeline.reasoning._resolve_sources({"sources": {"materials": ["M1"]}}, mid)
print(json.dumps({"at": holder.index("480万円"), "sent": "480万円" in materials,
                  "card": card["materials"][0]["snippet"]}))
""")
        self.assertGreater(out["at"], 400)
        self.assertTrue(out["sent"])
        self.assertIn("480万円", out["card"])

    def test_words_of_other_widths_and_endings_are_the_same_words(self):
        out = self.run_app("""
mid, _ = meeting({"a": "新しいＡＰＩの仕様はｻｰﾊﾞの更新後に確定する。", "b": "The budgets were planned in the spring."})
print(json.dumps({"found": [[r["name"] for r in files.retrieve(q, meeting_id=mid)]
                            for q in ("APIの話です", "サーバはどうなりますか", "Is there a budget plan?")],
                  "inside_another_word": rank.rank("cat", ["A category of its own.", "Concatenated."])}))
""")
        self.assertEqual(out["found"], [["a"], ["a"], ["b"]])
        self.assertEqual([score for score, _ in out["inside_another_word"]], [0.0, 0.0])

    def test_a_weak_match_in_a_critical_document_does_not_push_out_the_best_one(self):
        out = self.run_app("""
many = {f"weak{i}": f"会議の予算の話は別紙にまとめる。番号{i}。" for i in range(3)}
docs = {**many, "exact": "来期の広告予算の上限は480万円とする。", "other": "机の配置換えは年度末に行う。"}
mid, _ = meeting(docs, {name: 2 for name in many} | {"other": 2})
got = files.retrieve("来期の広告予算の上限はいくらですか", meeting_id=mid)
print(json.dumps({"names": [r["name"] for r in got], "priority": [r["priority"] for r in got]}))
""")
        self.assertEqual(out["names"][0], "exact")  # weak matches in critical documents do not rank above it
        self.assertEqual(sorted(out["names"]), ["exact", "other", "weak0", "weak1", "weak2"])
        self.assertEqual(out["priority"], [1, 2, 2, 2, 2])

    def test_a_critical_document_sends_its_best_passage(self):
        out = self.run_app("""
mid, ids = meeting({"plan": fx.documents("ja")["開発計画.txt"], "money": "来期の広告予算は480万円を上限とする。" * 3},
                   {"plan": 2})
got = files.retrieve("広告の予算はいくらですか", meeting_id=mid)
plan = [r for r in got if r["name"] == "plan"]
quiet = files.retrieve("ログイン画面の改修は誰が担当ですか", meeting_id=mid)
print(json.dumps({"opening": plan[0]["text"].startswith(files.get_text(ids["plan"])[:40]),
                  "found": "佐藤さん" in quiet[0]["text"], "names": sorted(r["name"] for r in got)}))
""")
        self.assertEqual(out, {"opening": True, "found": True, "names": ["money", "plan"]})

    def test_english_keeps_the_room_it_had(self):
        # A question in other words than the document's: what the search of whole words finds still goes.
        out = self.run_app("""
mid, _ = meeting({"note": "The public release is set for 18 March."})
print(json.dumps([len(files.retrieve(q, meeting_id=mid)) for q in ("When do we launch the thing?", "Lovely weather today.")]))
""")
        self.assertEqual(out, [1, 0])


if __name__ == "__main__":
    unittest.main()
