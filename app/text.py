"""Deterministic text utilities. No external NLP models, no network."""
from __future__ import annotations

import math
import re
from collections import Counter

STOP = frozenset("""
a about above after again against all also am an and any are aren as at be because been before
being below between both but by can cannot could did do does doing down during each even ever every
few for from further had has have having he her here hers herself him himself his how i if in into
is it its itself just like made make many may me might more most much must my myself no nor not now
of off on once one only or other ought our ours ourselves out over own said say says same shall she
should since so some such than that the their theirs them themselves then there these they this
those though through to too under until up upon us very was we were what when where whether which
while who whom why will with within would you your yours yourself yourselves
""".split())

NEGATIONS = frozenset("not no never none neither nor cannot can't isn't aren't wasn't weren't "
                      "didn't doesn't don't won't wouldn't couldn't shouldn't hasn't haven't deny denies denied "
                      "reject rejects rejected refuse refuses refused fail fails failed without".split())

ATTRIBUTION = re.compile(
    r"\b(according to|said|say|says|told|tell|reported|reports|announced|confirmed|claimed|"
    r"stated|added|explained|warned|argued|estimated|alleged|sources?|officials?|"
    r"spokesperson|spokesman|spokeswoman|agency|ministry|statement)\b", re.I)

HEDGE = re.compile(r"\b(allegedly|reportedly|appears?|apparently|suggests?|may|might|"
                   r"could|possibly|unclear|unconfirmed|claims?|purportedly|seems?)\b", re.I)

EVENTIVE = re.compile(r"\b(kill|killed|killing|dead|death|deaths|die|died|injure|injured|wound|wounded|"
                      r"strike|strikes|attack|attacks|bomb|shelling|shell|raid|arrest|arrested|"
                      r"approve|approved|pass|passed|sign|signed|ban|banned|raise|raised|cut|"
                      r"resign|resigned|elect|elected|vote|voted|rule|ruled|verdict|convict|"
                      r"announce|announced|launch|launched|agree|agreed|reject|rejected|"
                      r"detain|detained|sentence|sentenced|charge|charged|rescue|recover)\b", re.I)

_ABBR = {"mr", "mrs", "ms", "dr", "prof", "sen", "rep", "gov", "st", "jr", "sr", "inc", "ltd",
         "co", "corp", "vs", "etc", "no", "vol", "fig", "gen", "col", "lt", "sgt", "capt", "rev",
         "hon", "pres", "supt", "det", "cmdr", "adm", "maj", "pvt", "cpl", "dept", "univ", "assn",
         "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
         "e.g", "i.e", "u.s", "u.k", "a.m", "p.m", "approx", "est", "dist", "mt", "ft"}

WORD_NUM = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "dozen": 12, "hundred": 100,
}

_SENT_END = re.compile(r"(?<=[.!?])[\"')\]]*\s+(?=[\"'(\[]?[A-Z0-9\u2018\u201c])")
_MULTI_DOT = re.compile(r"\b([A-Za-z]\.){2,}")


def normalize(text: str) -> str:
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    text = text.replace("\u2014", " -- ").replace("\u2013", "-")
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    return text.strip()


def _light(text: str) -> str:
    """Whitespace tidy only. Punctuation is preserved so quoted material stays
    verbatim: a tool that asks to be trusted must not silently rewrite its evidence."""
    return re.sub(r"[ \t\u00a0]+", " ", text).strip()


def split_sentences(text: str) -> list[str]:
    """Sentence split that survives abbreviations, decimals and multi-dot acronyms."""
    text = _light(text)
    text = _MULTI_DOT.sub(lambda m: m.group(0).replace(".", "\u0001"), text)
    parts: list[str] = []
    for chunk in text.split("\n"):
        chunk = chunk.strip()
        if not chunk:
            continue
        start = 0
        for m in _SENT_END.finditer(chunk):
            cand = chunk[start:m.start()]
            tail = re.search(r"([A-Za-z.]+)$", cand.strip())
            if tail:
                word = tail.group(1).lower().rstrip(".")
                if word in _ABBR or re.fullmatch(r"\d+", word):
                    continue
                if len(word) == 1:
                    continue
            s = cand.strip()
            if s:
                parts.append(s)
            start = m.end()
        rest = chunk[start:].strip()
        if rest:
            parts.append(rest)
    return [p.replace("\u0001", ".") for p in parts if p]


def stem(word: str) -> str:
    w = word
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    for suf in ("ingly", "edly", "ations", "ation", "ments", "ment", "ings", "ing", "ers",
                "er", "ed", "es", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            w = w[: -len(suf)]
            break
    if len(w) > 3 and w.endswith("e"):
        w = w[:-1]
    return w


def tokens(text: str, keep_stop: bool = False) -> list[str]:
    raw = re.findall(r"[A-Za-z][A-Za-z'\-]*|\d[\d,\.]*", normalize(text).lower())
    out = []
    for t in raw:
        t = t.strip("'-")
        if not t:
            continue
        if not keep_stop and t in STOP:
            continue
        out.append(stem(t) if not t[0].isdigit() else t)
    return out


def content_set(text: str) -> set[str]:
    return set(tokens(text))


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def cosine(c1: Counter, c2: Counter) -> float:
    if not c1 or not c2:
        return 0.0
    dot = sum(v * c2.get(k, 0) for k, v in c1.items())
    if not dot:
        return 0.0
    n1 = math.sqrt(sum(v * v for v in c1.values()))
    n2 = math.sqrt(sum(v * v for v in c2.values()))
    return dot / (n1 * n2) if n1 and n2 else 0.0


def strip_numbers(text: str) -> str:
    text = re.sub(r"\d[\d,\.]*", " ", text)
    text = re.sub(r"\b(" + "|".join(WORD_NUM) + r")\b", " ", text, flags=re.I)
    return text


def extract_numbers(text: str) -> list[dict]:
    """Numeric claims with the local noun context used to tell which quantity is which."""
    text = normalize(text)
    found: list[dict] = []
    seen: set[int] = set()
    for m in re.finditer(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(%|percent|million|billion|thousand)?",
                         text, re.I):
        if m.start() in seen:
            continue
        seen.add(m.start())
        raw = m.group(1).replace(",", "")
        try:
            val = float(raw)
        except ValueError:
            continue
        if not m.group(2) and val.is_integer() and 1900 <= val <= 2100:
            continue
        if _is_date_like(text, m.start(), m.end()):
            continue
        found.append(_num_record(text, m.start(), m.end(), val, m.group(0).strip(), m.group(2)))
    for m in re.finditer(r"\b(" + "|".join(WORD_NUM) + r")\b", text, re.I):
        val = WORD_NUM[m.group(1).lower()]
        following = re.findall(r"[A-Za-z]+", text[m.end(): m.end() + 40])
        if not following or following[0].lower() in STOP:
            continue
        found.append(_num_record(text, m.start(), m.end(), float(val), m.group(1), None))
    found.sort(key=lambda r: r["start"])
    return found


_MONTHS = ("january|february|march|april|may|june|july|august|september|october|november|december"
           "|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec")


def _is_date_like(text: str, start: int, end: int) -> bool:
    """Suppress day/month/year fragments so they are never read as quantities."""
    before = text[max(0, start - 24):start]
    after = text[end:end + 12]
    if re.search(r"\d{4}\s*[-/]\s*\d{1,2}\s*[-/]\s*\d{1,2}\s*$", before):
        return True
    if re.match(r"\s*[-/]\s*\d", after):
        return True
    if re.search(r"(?i)\b(" + _MONTHS + r")\.?\s+(the\s+)?$", before):
        return True
    if re.match(r"(?i)\s*(st|nd|rd|th)\b", after):
        return True
    if re.match(r"\s*,\s*\d{4}\b", after):
        return True
    if re.match(r"(?i)\s*(" + _MONTHS + r")\b", after):
        return True
    if re.match(r"\s*:\s*\d{2}", after):
        return True
    return False


def _num_record(text: str, start: int, end: int, val: float, raw: str, unit: str | None) -> dict:
    # A tight window: a wide one bleeds neighbouring clauses into the context and
    # makes two unrelated quantities look like the same quantity.
    window = text[max(0, start - 55): min(len(text), end + 55)]
    ctx = set(tokens(window))
    ctx.discard(stem(raw.lower()))
    return {"start": start, "end": end, "value": val, "raw": raw,
            "unit": (unit or "").lower(), "context": ctx}


def attribution_ratio(text: str) -> tuple[int, int]:
    sents = split_sentences(text)
    if not sents:
        return 0, 0
    attributed = sum(1 for s in sents if ATTRIBUTION.search(s))
    return attributed, len(sents)


def hedge_ratio(text: str) -> float:
    sents = split_sentences(text)
    if not sents:
        return 0.0
    return sum(1 for s in sents if HEDGE.search(s)) / len(sents)


_PRONOUN_AGENT = re.compile(r"\b(he|she|they|it|we|i|you)\b", re.I)


def has_explicit_agent(sentence: str) -> bool:
    """True when a sentence names who acted rather than using a passive/personless frame."""
    if re.search(r"\b(by|from)\s+[A-Z][\w'\-]+", sentence):
        return True
    head = sentence.split(",")[0]
    words = head.split()
    for w in words[:6]:
        if w[:1].isupper() and w.lower() not in STOP and not _PRONOUN_AGENT.fullmatch(w):
            return True
    if _PRONOUN_AGENT.search(sentence[:40]):
        return True
    return False


def proper_nouns(text: str) -> set[str]:
    out: set[str] = set()
    for sent in split_sentences(text):
        for m in re.finditer(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)", sent):
            name = m.group(1)
            if m.start() == 0:
                name = name.split(" ", 1)[-1] if " " in name else ""
            if not name:
                continue
            toks = [t.lower() for t in name.split()]
            if any(t in STOP for t in toks):
                continue
            if len(name) < 3:
                continue
            out.add(name)
    return out
