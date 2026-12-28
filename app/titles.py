"""What a meeting is called, and who called it that (meetings.title_by):
"" nobody yet (the time alone), "auto" the time and the first words said, "ai" the
AI, "user" the person, whose title nothing here changes."""
import re

from . import db
from .asr import GREETING_RE, HALLUCINATIONS, STOCK_RE

# Titles the program made: what it may replace with another of its own.
OWN = ("", "auto", "ai")

# Characters of the first words kept: fewer where each one says more.
_WIDE, _NARROW = 14, 28
_LONGEST_AI = 40

_CJK = re.compile(r"[぀-ヿ㐀-䶿一-鿿가-힯豈-﫿]")
_SENTENCES = re.compile(r"(?<=[。！？!?\n])|(?<=\.)\s+")
_CLAUSES = re.compile(r"(?<=[，、,；;：:])")
_EDGES = " \t\r\n　、。，．,.!?！？;；:：…・~〜ー-—「」『』（）()[]【】\"'“”‘’"
# A clause that only greets, answers or gets going says nothing of what the meeting was.
_SMALL_TALK = re.compile(
    r"(?:(?:大家|各位)(?:早上|下午|晚上)?好|(?:你|您)们?好|(?:早上|上午|中午|下午|晚上)好|喂|好(?:的|了|啊|吧)?|嗯+|啊+|呃+|哦+|对(?:的|啊)?|"
    r"那(?:个|么)?|然后|就是(?:说)?|OK|(?:那|好)?(?:我们)?(?:现在)?(?:就)?开始(?:吧|了)?|(?:你们?)?(?:能|可以)?听(?:得)?(?:到|见)(?:我)?(?:说话)?(?:吗|了吗)?|"
    r"(?:谢谢|感谢)(?:大家|各位|你)?|辛苦了|(?:大家|各位)辛苦了|"
    r"(?:大家|各位)(?:早安|午安)|早安|午安|晚安|那個|那麼|然後|(?:你們?)?聽得到嗎|謝謝(?:大家|各位)?|對|開始吧|"
    r"はい(?:はい)?|ええ+(?:と)?|えっと|えーと|あの+|あー+|うん+|そう(?:です)?(?:ね)?|なるほど|じゃあ?|では|それでは|それじゃあ?|"
    r"(?:それでは|では|じゃあ)?(?:会議を)?(?:始め|はじめ)(?:ましょう(?:か)?|ます|させていただきます)|(?:音声|声)?(?:は)?聞こえ(?:て)?(?:い)?ますか|"
    r"(?:皆さん|みなさん)?(?:おはようございます|こんにちは|こんばんは)|(?:皆さん|みなさん)?お疲れ(?:様|さま)(?:です|でした)?|(?:本日も)?よろしくお願い(?:いた)?します|"
    r"ok(?:ay)?|yes|yeah|yep|right|so|well|um+|uh+|alright|all right|great|sure|cool|"
    r"(?:hi|hello|hey)(?: (?:everyone|everybody|all|there|guys))?|good (?:morning|afternoon|evening)(?: (?:everyone|everybody|all))?|"
    r"thanks?(?: you)?(?: (?:everyone|everybody|all|for (?:joining|coming)))?|"
    r"can (?:you|everyone|everybody) (?:all )?hear me|(?:ok(?:ay)? )?let(?:'|’)?s (?:get )?(?:start(?:ed)?|begin)"
    r")(?:啊|呀|吧|哈|ね|よ)?", re.I)
# Speech recognition hears these in silence.
_NOT_SAID = re.compile(r"字幕(?:by|：|:|志愿者|製作|制作)|点赞.{0,8}订阅|Amara\.org|ご視聴|チャンネル登録", re.I)
# A title that would fit any meeting.
_SAYS_NOTHING = re.compile(
    r"(?:本次|今天的|这次)?(?:会议|會議|会議|ミーティング|打ち合わせ)?の?(?:纪要|紀要|记录|記録|總結|总结|摘要|まとめ|議事録|要約)?|"
    r"(?:the )?(?:meeting|call)?(?: ?(?:minutes|notes|summary|recap))?|untitled", re.I)


def _weight(text):
    """How much a clause says: Chinese and Japanese characters, or two for each other word."""
    wide = len(_CJK.findall(text))
    return wide + 2 * len(re.findall(r"[A-Za-z0-9]+", _CJK.sub(" ", text)))


def _is_small_talk(clause):
    bare = clause.strip(_EDGES)
    return (not bare or bare in HALLUCINATIONS or bool(GREETING_RE.match(bare)) or bool(STOCK_RE.match(bare))
            or bool(_SMALL_TALK.fullmatch(bare)))


def _cut(text):
    wide = len(_CJK.findall(text)) * 3 > len(text)
    limit = _WIDE if wide else _NARROW
    if len(text) <= limit:
        return text
    head = text[:limit]
    if not wide and " " in head and not text[limit].isspace():
        head = head.rsplit(" ", 1)[0]  # not through the middle of a word
    return head.rstrip(_EDGES) + "…"


def first_words(lines):
    """The start of the first sentence with something in it, or ""."""
    for line in lines:
        line = " ".join(str(line or "").split())
        if not line or line in HALLUCINATIONS or _NOT_SAID.search(line):
            continue
        for sentence in _SENTENCES.split(line):
            clauses = [c for c in _CLAUSES.split(sentence) if c]
            while clauses and _is_small_talk(clauses[0]):
                clauses.pop(0)
            said = "".join(clauses).strip(_EDGES)
            if _weight(said) >= 7:
                return _cut(said)
    return ""


def opening(meeting_id, any_line=False):
    """The first words of a meeting's captions, or "". Its first lines only. With
    `any_line`, a meeting of greetings and short answers alone gives its first of those."""
    rows = db.query("SELECT text, corrected_text FROM utterances WHERE meeting_id=? ORDER BY id LIMIT 30",
                    (meeting_id,))
    lines = [" ".join(str(r["corrected_text"] or r["text"] or "").split()) for r in rows]
    found = first_words(lines)
    if not found and any_line:
        found = next((_cut(line.strip(_EDGES)) for line in lines
                      if line.strip(_EDGES) and line not in HALLUCINATIONS and not _NOT_SAID.search(line)), "")
    return found


def local(meeting_id, when, default, suffix=""):
    """(title, who) without any AI: the time and the first words; the time alone,
    `default`, where nothing was said."""
    words = opening(meeting_id)
    return (f"{when:%Y-%m-%d %H:%M} {words}{suffix}", "auto") if words else (default, "")


def from_ai(answered):
    """The title in a model's answer, tidied, or "" where it cannot serve as one."""
    title = " ".join(str(answered or "").split()).strip(" 　「」『』《》\"'“”‘’#*`。.，,、:：;；-—")
    if not title or _SAYS_NOTHING.fullmatch(title):
        return ""
    return title if len(title) <= _LONGEST_AI else title[:_LONGEST_AI - 1].rstrip() + "…"


def write(meeting_id, title, who, over=OWN):
    """Writes a title the program made, over one that `over` names and never over the
    person's. One statement, so a rename made meanwhile is not lost."""
    if db.present("meetings", {"title_by": who}):
        marks = ",".join("?" * len(over))
        db.execute(f"UPDATE meetings SET title=?, title_by=? WHERE id=? AND COALESCE(title_by, '') IN ({marks})",
                   (title, who, meeting_id, *over))
        return
    # The column could not be added: only an unnamed meeting is named.
    row = db.query_one("SELECT title FROM meetings WHERE id=?", (meeting_id,))
    if row and db.is_default_title(row["title"]):
        db.execute("UPDATE meetings SET title=? WHERE id=? AND title IS ?", (title, meeting_id, row["title"]))


def rename(meeting_id, title, shown):
    """The person's title. `shown` is what the meeting was called when nothing was stored:
    sending back what was there is not a rename. False when nothing changed."""
    row = db.query_one("SELECT title FROM meetings WHERE id=?", (meeting_id,))
    if not row or not title or title == (row["title"] or shown):
        return False
    db.update("meetings", meeting_id, {"title": title[:40], "title_by": "user"})
    return True
