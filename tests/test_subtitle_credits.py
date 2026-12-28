"""A caption credit written for silence or noise is not a line; a sentence about subtitles is.

The recognition model is a stub: what it would write is given to it.
"""
import types
import unittest

import numpy as np

from app.asr import ASR, is_credit

CREDITS = [
    "字幕by索兰娅", "字幕 by 索兰娅", "CC字幕by J Chong", "CC字幕by…", "中文字幕by索兰娅", "字幕製作人Zither Harp", "字幕制作 J.Chong", "Zither Harp",
    "字幕志愿者 杨茜茜", "中文字幕志愿者 李宗盛", "字幕志願者：王明", "中文字幕——Yurly",
    "请不吝点赞 订阅 转发 打赏支持明镜与点点栏目", "請不吝點贊訂閱轉發打賞支持明鏡與點點欄目", "明镜与点点栏目",
    "优优独播剧场——YoYo Television Series Exclusive", "由 Amara.org 社群提供的字幕", "字幕由Amara.org社区提供",
    "Subtitles by the Amara.org community", "詞曲 李宗盛", "(字幕by索兰娅)",
]

# Real things said in a meeting that come close to a credit.
SAID = [
    "字幕", "字幕由王敏负责。", "中文字幕由王敏負責", "这个视频的字幕是谁做的。", "字幕志愿者招到几个人了？", "字幕志愿者招到几个人了。",
    "字幕志愿者 到齐了", "字幕志愿者 请举手", "字幕by周五给我", "字幕 by Friday 交", "字幕by谁来做？", "字幕by next week",
    "中文字幕组下周交稿", "请大家在结尾提醒观众点赞和订阅", "我们的订阅用户比上个月多了。", "字幕先做中文版，by the way 英文下周。",
    "Amara.org 这个网站的字幕功能不错", "字幕制作人是谁？", "中文字幕 - 第一版", "词曲是李宗盛写的", "李宗盛",
    "英語の字幕は誰が作りますか。", "字幕の担当は佐藤さんです。", "ご視聴ありがとうございましたの画面は削ってください",
    "チャンネル登録者は先月より増えました。", "はい", "好的", "Thank you.",
    "Who is making the subtitles for this video?", "The captions come from Amara.org, don't they?",
]


class CreditTests(unittest.TestCase):
    def test_a_line_that_is_only_a_credit(self):
        self.assertEqual([t for t in CREDITS if not is_credit(t)], [])

    def test_a_sentence_that_was_said(self):
        self.assertEqual([t for t in SAID if is_credit(t)], [])

    def test_transcription_drops_the_credit_and_says_why(self):
        engine = ASR()
        heard = []

        def transcribe(audio, **options):
            return [types.SimpleNamespace(text=heard[-1], no_speech_prob=0.45, avg_logprob=-0.7)], \
                types.SimpleNamespace(language="zh")

        engine.engine = types.SimpleNamespace(transcribe=transcribe)
        got = []
        for text in ("字幕by索兰娅", "字幕由王敏负责"):
            heard.append(text)
            got.append((engine.transcribe(np.zeros(16000, dtype=np.float32), language="zh")[0], engine.last_drop))
        self.assertEqual(got, [(None, "subtitle_credit"), ("字幕由王敏负责", None)])


if __name__ == "__main__":
    unittest.main()
