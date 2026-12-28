"""A Chinese meeting's captions in Simplified characters (app/simplified.py)."""
import hashlib
import pathlib
import tempfile
import unittest

from test_connector import PRELUDE
from test_data_layer import run

ROOT = pathlib.Path(__file__).resolve().parents[1]
# Of app/simplified.txt, as scripts/make_simplified.py wrote it from the pinned archive.
TABLE_SHA256 = "8fe7ad86ade16a8ea438b1c7da22df3848107bd2dd420334724308af47f369b8"

# (as recognised, as kept): one Traditional character each, told apart by its word.
PAIRS = [("頭髮長得很快，公司也在發展", "头发长得很快，公司也在发展"),
         ("皇后出場以後再說", "皇后出场以后再说"),
         ("這裡很乾淨，幹部都在", "这里很干净，干部都在"),
         ("裡面有一隻貓，麵條放在檯面上", "里面有一只猫，面条放在台面上"),
         ("臺灣的日曆和歷史", "台湾的日历和历史"),
         ("系統的關係要聯繫起來", "系统的关系要联系起来"),
         ("他看著我，接著說下去", "他看着我，接着说下去"),
         ("這本原著很顯著地寫著", "这本原著很显著地写着"),
         ("什麼時候開會？我覺得後天比較好。", "什么时候开会？我觉得后天比较好。"),
         ("乾隆和乾坤的故事", "乾隆和乾坤的故事")]
SIMPLIFIED = ["头发和发展，皇后和以后，干净和干部，里面和公里。", "这本原著很著名，作者很卓著。",
              "Let's ship v2.4 on 1/20, OK? 100% 没问题！", "什么时候开会？我们看着办。"]
JAPANESE = ["会議を始めます", "発表は経済についてです", "後で確認します", "會議の資料を後で送ります"]

CONVERT = r'''
import json, sys
from app import config, connector, simplified
from app.context import glossary
pairs, plain, japanese = json.loads({given!r})
config.update({{"src_lang": "zh", "ui_lang": "zh"}})
out = {{"pairs": [simplified.line(a, "zh") for a, _ in pairs], "plain": [simplified.line(t, "zh") for t in plain],
       "empty": simplified.line("", "zh"), "japanese_line": [simplified.line(t, "zh") for t in japanese],
       "heard_as_japanese": simplified.line("會議資料", "ja")}}

said = "這個問題讓張偉跟進"
kept = {{}}
for meeting in ("zh", "ja", "en"):
    for ui in ("zh", "zh-Hant", "ja", "en"):
        config.update({{"src_lang": meeting, "ui_lang": ui}})
        kept[meeting + "/" + ui] = simplified.line(said, meeting) != said
out["converted_when"] = [k for k, v in kept.items() if v]
config.update({{"src_lang": "ja", "ui_lang": "zh"}})
out["japanese_meeting"] = [simplified.line(t, "ja") for t in japanese + ["経済", "會議"]]

# The plugin's own copy speaks the panel's language, whatever was chosen here.
config.update({{"src_lang": "zh", "ui_lang": "en", "plugin_lang": "zh"}})
out["panel_elsewhere"] = simplified.line(said, "zh") != said  # not the plugin's copy
connector.own_copy = lambda: True
out["panel_zh"] = simplified.line(said, "zh") != said
config.update({{"ui_lang": "zh", "plugin_lang": "zh-Hant"}})
out["panel_hant"] = simplified.line(said, "zh") != said
connector.own_copy = lambda: False

config.update({{"ui_lang": "zh", "plugin_lang": "", "self_name": "陳後主", "my_names": ["小喬喬"]}})
glossary.save(["鍾麵館", "OpenCC"])
out["own_words"] = simplified.line("陳後主和小喬喬約在鍾麵館後面討論 OpenCC 的詞彙", "zh")

def broken():
    raise OSError("no table")
simplified._table = broken
out["broken"] = simplified.line("這句話不能丟", "zh")
print(json.dumps(out, ensure_ascii=False))
'''

# From recognition to what is kept and what a connected app is given.
MEETING = PRELUDE + r"""
import datetime
def heard(text):
    pipeline.asr.transcribe = lambda audio, language=None: (text, language)
    pipeline._process_segment(pipeline.meeting_id, "sys", datetime.datetime.now(),
                              np.full(16000 * 4, 0.1, dtype="float32"))
who = pair()
config.update({"src_lang": "{meeting}", "out_lang": "en", "ui_lang": "zh"})
uuid = start(who)
heard("{said}")
row = db.query_one("SELECT text FROM utterances WHERE meeting_id=? ORDER BY id DESC", (number(uuid),))
view = ask(who, "GET", "/v1/meeting/" + uuid)[1]
print(json.dumps({"kept": row["text"], "given": [line["text"] for line in view["lines"]]}, ensure_ascii=False))
"""


class SimplifiedTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = pathlib.Path(folder.name) / "data"

    def test_only_a_chinese_meeting_under_a_simplified_interface_is_converted(self):
        import json
        out = run(CONVERT.format(given=json.dumps([PAIRS, SIMPLIFIED, JAPANESE])), self.data)
        self.assertEqual(out["pairs"], [want for _, want in PAIRS])
        self.assertEqual(out["plain"], SIMPLIFIED)
        self.assertEqual(out["empty"], "")
        self.assertEqual(out["japanese_line"], JAPANESE)
        self.assertEqual(out["heard_as_japanese"], "會議資料")
        self.assertEqual(out["converted_when"], ["zh/zh"])
        self.assertEqual(out["japanese_meeting"], JAPANESE + ["経済", "會議"])
        self.assertEqual((out["panel_elsewhere"], out["panel_zh"], out["panel_hant"]), (False, True, False))
        self.assertEqual(out["own_words"], "陳後主和小喬喬约在鍾麵館后面讨论 OpenCC 的词汇")
        self.assertEqual(out["broken"], "這句話不能丟")

    def test_what_is_kept_and_what_a_connected_app_gets_are_the_same_words(self):
        for meeting, said, want in (("zh", "我們下週再確認這個功能", "我们下周再确认这个功能"),
                                    ("ja", "來週の会議で確認します", "來週の会議で確認します")):
            with self.subTest(meeting=meeting):
                self.setUp()
                out = run(MEETING.replace("{meeting}", meeting).replace("{said}", said), self.data)
                self.assertEqual(out, {"kept": want, "given": [want]})

    def test_the_tables_are_the_ones_that_were_checked(self):
        table = (ROOT / "app" / "simplified.txt").read_bytes()
        self.assertEqual(hashlib.sha256(table).hexdigest(), TABLE_SHA256)
        licence = (ROOT / "app" / "simplified.LICENSE.txt").read_text(encoding="utf-8")
        self.assertIn("END OF TERMS AND CONDITIONS", licence)


if __name__ == "__main__":
    unittest.main()
