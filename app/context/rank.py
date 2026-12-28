"""Which passages of the selected documents go with what was just said.

Japanese and Chinese are written without spaces, so a sentence cannot be looked
up as a word: it is compared by its pairs of characters. Other writing and
numbers are compared by words. A rare term counts for more than a common one.
"""
import math
import re
import unicodedata

EXCERPT_CHARS = 400
SNIPPET_CHARS = 120
LEAD_CHARS = 60     # kept in front of the first term found, to say what it is about
MIN_WEIGHT = 1.0    # one term that says something, or two that half do
MIN_SHARE = 0.3     # of the best passage's score

# Full-width letters and digits and half-width kana are written out as usual, one
# character for one, so that a position in the folded text is one in the original.
_WIDE = "\uff10-\uff19\uff21-\uff3a\uff41-\uff5a\uff66-\uff9f"
_ANY_WIDE = re.compile(f"[{_WIDE}]")
_FOLD = {cp: n for cp in range(0xFF10, 0xFFA0)
         if _ANY_WIDE.match(chr(cp)) and len(n := unicodedata.normalize("NFKC", chr(cp))) == 1}

_CJK = "\u3005\u3006\u3041-\u309f\u30a1-\u30fa\u30fc-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002ffff"
_CJK_RUN = re.compile(f"[{_CJK}]+")
_WORD = re.compile(f"(?:(?![{_CJK}])[^\\W_])+")
_IN_WORD = f"(?:(?![{_CJK}])[^\\W_])"

_STOP_WORDS = frozenset("""
a about all also am an and any are as at be been being but by can could did do does for from get got had
has have he her here hi him his how i if in into is it its just know let lets like many may me might more
much must my need no not now of ok okay on one or our out please really right say said see shall she should
so some tell than thank thanks that the their them then there these they thing things think this those to
too us very want was we well good sounds check were what when where which who why will with would yeah yes you your
""".split())
# Pairs that are in any sentence, whatever it is about. Pairs of hiragana are left out altogether.
_STOP_PAIRS = frozenset("""
我们 你们 他们 這個 这个 那个 那個 这些 那些 這些 什么 什麼 怎么 怎麼 多少 一下 一个 一個 一些 现在 現在 可以 没有 沒有
还有 還有 就是 然后 然後 因为 因為 所以 但是 如果 大家 觉得 覺得 知道 这样 這樣 那样 那樣 时候 時候 请问 請問 可能 应该 應該
目前 关于 關於 进行 進行 一起 還是 还是 有没 有沒 好的 问题 問題
""".split())
_GRAMMAR = frozenset("了吗嗎呢吧啊呀么麼是")  # Chinese: a pair with one of these is not a word


def fold(text):
    if _ANY_WIDE.search(text):  # translating is slow, and most passages need none of it
        text = text.translate(_FOLD)
    return text.lower()


def _hiragana(char):
    return "\u3041" <= char <= "\u309f"


def _pair_weight(pair):
    hira = _hiragana(pair[0]) + _hiragana(pair[1])
    if hira == 2 or pair in _STOP_PAIRS or pair[0] in _GRAMMAR or pair[1] in _GRAMMAR:
        return 0.0
    return 0.5 if hira or "的" in pair else 1.0


def _stem(word):
    if not (len(word) >= 4 and word.isascii() and word.isalpha()):
        return word
    for end in ("ing", "ed", "es", "s"):
        if word.endswith(end) and len(word) - len(end) >= 3 and not (end == "s" and word.endswith("ss")):
            cut = word[:-len(end)]
            if end in ("ing", "ed") and cut[-1] == cut[-2] and cut[-1] not in "aeiouls":
                cut = cut[:-1]  # planned, shipping
            return cut
    return word


def terms(query):
    """{term: (weight, pattern)}. A pair of characters has no pattern: it is found as it is."""
    text = fold(unicodedata.normalize("NFKC", query or ""))
    found = {}
    for run in _CJK_RUN.findall(text):
        for i in range(len(run) - 1):
            pair = run[i:i + 2]
            weight = _pair_weight(pair)
            if weight:
                found[pair] = (weight, None)
    for word in _WORD.findall(text):
        if len(word) < 2 or word in _STOP_WORDS or not word.strip("0"):
            continue
        stem = _stem(word)
        if word.isdigit():
            end = ""
        elif len(stem) >= 4:
            end = "[a-z]{0,3}"  # budget finds budgets and budgeting
        else:
            end = "(?:s|es)?"
        found[stem] = (1.0, re.compile(f"(?<!{_IN_WORD}){re.escape(stem)}{end}(?!{_IN_WORD})"))
    return found


def _positions(text, term, pattern):
    # Looked for as it is first: a pattern tried at every character is far slower.
    found, at = [], text.find(term)
    while at >= 0:
        if pattern is None or pattern.match(text, at):
            found.append(at)
        at = text.find(term, at + 1)
    return found


def rank(query, texts):
    """[(score, hits)] for each of `texts`; a score of 0 is a passage that has nothing to do with it.

    `hits` are (position, term, value), in the text as given.
    """
    wanted = terms(query)
    if not wanted or not texts:
        return [(0.0, [])] * len(texts)
    folded = [fold(t) for t in texts]
    found = [{} for _ in texts]
    for term, (_weight, pattern) in wanted.items():
        for i, text in enumerate(folded):
            at = _positions(text, term, pattern)
            if at:
                found[i][term] = at
    in_texts = {term: sum(term in f for f in found) for term in wanted}
    out = []
    for matches in found:
        score, weight, hits = 0.0, 0.0, []
        for term, at in matches.items():
            rarity = math.log(1 + (len(texts) - in_texts[term] + 0.5) / (in_texts[term] + 0.5))
            value = wanted[term][0] * rarity
            weight += wanted[term][0]
            score += value * len(at) * 2.2 / (len(at) + 1.2)
            hits += [(p, term, value) for p in at]
        out.append((score, sorted(hits)) if weight >= MIN_WEIGHT else (0.0, []))
    return out


def window(text, hits):
    """(start of the excerpt, start of the snippet): around where most of what was asked stands."""
    if not hits:
        return 0, 0
    reach = EXCERPT_CHARS - LEAD_CHARS
    best, anchor = -1.0, 0
    for i, (at, _term, _value) in enumerate(hits):
        near = {}
        for p, term, value in hits[i:]:
            if p >= at + reach:
                break
            near[term] = value
        total = sum(near.values())
        if total > best:
            best, anchor = total, at
    start = max(0, anchor - LEAD_CHARS)
    if start:
        # Begin at a line or a sentence where one starts between here and the term.
        boundary = re.search(r"\n|[。！？]|[.!?] ", text[start:anchor])
        if boundary:
            start += boundary.end()
    return min(start, max(0, len(text) - EXCERPT_CHARS)), start
