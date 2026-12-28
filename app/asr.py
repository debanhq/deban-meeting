import os
import re
import unicodedata
import zlib

import numpy as np

from . import config, models

HALLUCINATIONS = {
    "ご視聴ありがとうございました", "ご視聴ありがとうございました。",
    "チャンネル登録お願いします", "チャンネル登録よろしくお願いします",
    "字幕視聴ありがとうございました", "おやすみなさい", "はい。", "ん。",
}
_LEAD = r"^(はい|ええ|うん|あ|あの|えー)?"
GREETING_RE = re.compile(_LEAD + r"(おはよう(ございます)?|こんにちは|こんばんは|はじめまして|おやすみ(なさい)?|"
                         r"good ?(morning|afternoon|evening)|hello|hi)$", re.I)
STOCK_RE = re.compile(
    _LEAD + r"(どうも)?(ありがとう(ございま(す|した))?|お疲れ様?でした|おつかれさまでした|よろしくお願い(致|いた)?します|"
    r"ご視聴ありがとうございました|失礼します|お願いします|thank ?you( ?very ?much)?|thanks( ?for ?watching)?|"
    r"おはよう(ございます)?|こんにちは|こんばんは|はじめまして|おやすみ(なさい)?)$", re.I)
# Credits of subtitled videos, which the model writes for silence and noise. Each is
# the form of a credit: a sentence that only talks about subtitles is not one.
CREDIT_RE = re.compile("|".join((
    # "字幕by周五给我" is someone saying when: a day, a question or a task is not a name.
    r"(?:(?:cc|中文) ?)*字幕 ?by(?![a-z])"
    r"(?!.*(?:[周週谁誰吗嗎呢吧交给給做天月号號]|星期|礼拜|禮拜|day|tomorrow|next|end of))[^,。.!?、]{0,30}",
    r"(?:中文)?字幕(?:製作|制作)(?:人|者)? ?:? ?[a-z][a-z .&-]{1,30}",
    r"(?:中文)?字幕(?:志愿者|志願者)(?: ?: ?| )[王李张張刘劉陈陳杨楊黄黃赵趙吴吳周徐孙孫马馬朱胡郭何林罗羅高][^ ,。!?了吗嗎呢吧的]{1,2}",
    r"中文字幕 ?[—–:-]+ ?[a-z]{2,20}",
    r"zither harp",
    r"(?:请|請)?不吝(?:点|點)(?:赞|贊|讚)[ ,、]*(?:订阅|訂閱)[ ,、]*(?:转发|轉發)[ ,、]*打(?:赏|賞).{0,20}",
    r"(?:支持)?明(?:镜|鏡)(?:与|與)(?:点点|點點)(?:栏目|欄目)?",
    r"(?:优优|優優)(?:独|獨)播(?:剧场|劇場)(?:[ —–-]*yoyo television series exclusive)?",
    r"yoyo television series exclusive",
    r"(?:(?:中文)?字幕)?由 ?amara\.org ?(?:社区|社區|社群)(?:提供)?(?:的)?(?:字幕)?(?:提供)?",
    r"(?:subtitles?|captions?) (?:by|from) (?:the )?amara\.org(?: community)?",
    r"(?:词曲|詞曲) ?:? ?李宗盛",
)))
STOCK_NO_SPEECH = 0.3
STOCK_LOGPROB = -0.8


def is_credit(text):
    """Whether the whole line is such a credit and nothing else."""
    line = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    return bool(CREDIT_RE.fullmatch(line.strip(" .。!?,、…~〜♪♫※()[]【】《》「」『』-—–:")))


class ASR:
    def __init__(self, glossary_terms=()):
        self.engine = None
        self.last_conf = {}
        self.last_drop = None  # why the last piece gave no text, as a word for the log
        self.set_glossary(glossary_terms)

    def set_glossary(self, terms):
        terms = list(dict.fromkeys([*(config.get("my_names") or []), *(terms or [])]))
        self.terms = [t for t in terms if t.strip()]
        self.prompt = ", ".join(self.terms)[:200] if self.terms else None
        self.patterns = []
        for t in self.terms:
            if len(t) >= 4 and re.fullmatch(r"[A-Za-z0-9]+", t):
                p = re.compile(r"[\s\-・]{0,2}".join(re.escape(c) for c in t), re.IGNORECASE)
                self.patterns.append((p, t))

    def warmup(self):
        from faster_whisper import WhisperModel

        source = models.ensure(models.WHISPER)
        self.engine = WhisperModel(str(source), device="cpu", compute_type="int8",
                                   cpu_threads=min(os.cpu_count() or 1, 8))
        self.transcribe(np.zeros(16000, dtype=np.float32), language=config.get("src_lang"))

    def correct(self, text):
        for p, t in self.patterns:
            text = p.sub(t, text)
        return text

    @staticmethod
    def normalize(audio):
        rms = float(np.sqrt(np.mean(audio ** 2)))
        if 0 < rms < 0.03:
            audio = np.clip(audio * min(0.05 / rms, 10.0), -1.0, 1.0)
        return audio

    def transcribe(self, audio, language=None):
        if self.engine is None:
            raise RuntimeError("Transcription model is still being prepared")
        segments, info = self.engine.transcribe(
            self.normalize(audio), language=language, task="transcribe",
            condition_on_previous_text=False, no_speech_threshold=0.5,
            initial_prompt=self.prompt, beam_size=1, without_timestamps=True,
        )
        segments = list(segments)
        text = "".join(segment.text for segment in segments).strip()
        self.last_conf = {
            "no_speech": min((s.no_speech_prob for s in segments), default=0.0),
            "logprob": max((s.avg_logprob for s in segments), default=0.0),
        }
        self.last_drop = ("empty" if not text else "stock_hallucination" if text in HALLUCINATIONS
                          else "no_speech" if self.last_conf["no_speech"] > 0.6 else None)
        if not self.last_drop and is_credit(text):
            self.last_drop = "subtitle_credit"
        if self.last_drop:
            return None, None
        raw = text.encode()
        if len(raw) > 60 and len(zlib.compress(raw)) / len(raw) < 0.25:
            self.last_drop = "repetitive"
            return None, None
        plain = re.sub(r"[\s、。，,.!?！？~ー〜…・]", "", text)
        if STOCK_RE.match(plain) and (
                self.last_conf["no_speech"] > STOCK_NO_SPEECH or self.last_conf["logprob"] < STOCK_LOGPROB):
            self.last_drop = "stock_phrase"
            return None, None
        return self.correct(text), info.language or language
