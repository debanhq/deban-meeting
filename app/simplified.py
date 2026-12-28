"""Simplified characters for the lines recognition writes in a Chinese meeting.

Whisper often writes Mandarin in Traditional characters. They are converted with
OpenCC's tables (simplified.txt says where from), words before characters and the
longest first, only where the meeting's language is Chinese and Deban speaks
Simplified Chinese. What the person wrote as a name or a term stays as written."""
import functools
import logging
import pathlib
import re

from . import config
from .context import glossary
from .logging_setup import describe

log = logging.getLogger("simplified")

TABLE = pathlib.Path(__file__).with_name("simplified.txt")
_KANA = re.compile("[\u3041-\u3096\u30a1-\u30fa\uff66-\uff9d]")  # a line of Japanese is left alone
# 著 is 着 in Simplified where it marks something going on. The tables leave it, so it
# is changed here, and not inside the words that keep it.
_KEEPS = re.compile("合著|名著|巨著|昭著|著作|著名|著称|著述|著录|著者|著书|著式|著志|著于|著白|显著|原著|专著|"
                    "土著|编著|译著|论著|遗著|新著|拙著|卓著|撰著|见微知著|较著")
# Said often enough with nothing else Traditional in the sentence to tell by.
_BEFORE_ZHE = "看跟接随带沿朝本借凭向顺听坐站趁盯望抱拿等笑说想忙走活味有满开关穿戴靠围守挂躺握记"


@functools.cache
def _table():
    pairs = (line.split("\t") for line in TABLE.read_text(encoding="utf-8").splitlines()
             if line and not line.startswith("#"))
    words = dict(pairs)
    return words, max(map(len, words))


def _by_table(text):
    words, longest = _table()
    out, at = [], 0
    while at < len(text):
        for size in range(min(longest, len(text) - at), 0, -1):
            piece = text[at:at + size]
            if piece in words:
                out.append(words[piece])
                at += size
                break
        else:
            out.append(text[at])
            at += 1
    return "".join(out)


def _zhe(text, traditional):
    if "著" not in text:
        return text
    kept = {at for found in _KEEPS.finditer(text) for at in range(*found.span())}
    return "".join("着" if char == "著" and at not in kept and (traditional or (at and text[at - 1] in _BEFORE_ZHE))
                   else char for at, char in enumerate(text))


def _convert(text, own):
    pieces = [text]
    if own:
        pieces = re.split("(" + "|".join(map(re.escape, sorted(own, key=len, reverse=True))) + ")", text)
    out = [piece if n % 2 else _by_table(piece) for n, piece in enumerate(pieces)]
    traditional = out != pieces
    return "".join(piece if n % 2 else _zhe(piece, traditional) for n, piece in enumerate(out))


def line(text, heard=""):
    """`text` as it is to be kept: as recognised, unless this meeting and this
    interface are Simplified Chinese. Whatever goes wrong, no sentence is lost."""
    try:
        if not text or heard == "ja" or config.get("src_lang") != "zh" or config.language() != "zh" \
                or _KANA.search(text):
            return text
        own = {word for word in (config.get("self_name"), *config.get("my_names"), *glossary.load()) if word}
        return _convert(text, own)
    except Exception as error:
        log.warning("a line is kept as recognised: %s", describe(error))
        return text
