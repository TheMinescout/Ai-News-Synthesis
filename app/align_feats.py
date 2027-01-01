"""Structured features for deciding whether two claims describe the same sub-event.

Bag-of-words alone matched the wrong sentence: a casualty total and an unrelated
shooting both share {israeli, kill, gaza}. These features encode *why* two claims
belong together, and the reasons are surfaced to the reader as alignment evidence.
"""
from __future__ import annotations

import math
from collections import Counter

from .models import Claim
from .text import content_set, strip_numbers

EVENT_GROUPS: dict[str, tuple[str, ...]] = {
    "fatality": ("kill", "dead", "death", "die", "bodi", "fatal", "toll", "casualti", "corps"),
    "injury": ("injur", "wound", "hurt"),
    "attack": ("strik", "attack", "bomb", "shell", "raid", "assault", "target", "blast",
               "offens", "struck", "missile", "airstrik", "drone"),
    "adoption": ("approv", "pass", "adopt", "vote", "ratifi", "enact", "sign", "clear"),
    "rejection": ("reject", "fail", "block", "veto", "deni", "defeat"),
    "price": ("tariff", "rais", "cut", "pric", "tax", "increas", "decreas", "hike", "duti", "levi"),
    "detention": ("arrest", "detain", "jail", "prison", "sentenc", "convict", "charg", "custodi"),
    "agreement": ("agre", "deal", "truce", "ceasefir", "treati", "pact", "accord"),
    "rescue": ("rescu", "recover", "ambulanc", "civil", "defenc"),
    "displacement": ("displac", "flee", "refuge", "shelter", "evacu"),
}

_LOOKUP: dict[str, str] = {}
for _group, _words in EVENT_GROUPS.items():
    for _w in _words:
        _LOOKUP.setdefault(_w, _group)

GROUP_LABEL = {
    "fatality": "reported deaths", "injury": "reported injuries", "attack": "a military strike",
    "adoption": "an approval or passage", "rejection": "a rejection or failure",
    "price": "a change to tariffs, prices or taxes", "detention": "an arrest or sentence",
    "agreement": "a deal or ceasefire", "rescue": "rescues or recoveries",
    "displacement": "displacement",
}

# "attack" and "rescue" are context, not the point of a claim: most sentences in a
# war story mention one. They may support a link but must never be sufficient alone.
WEAK_GROUPS = frozenset({"attack", "rescue"})


def event_groups(claim: Claim) -> set[str]:
    return {_LOOKUP[t] for t in claim.content if t in _LOOKUP}


def num_category(n: dict) -> str:
    unit = (n.get("unit") or "").strip().lower()
    if unit in ("%", "percent"):
        return "percent"
    if unit in ("million", "billion", "thousand"):
        return "magnitude"
    return "count"


def primary_figure(claim: Claim) -> dict | None:
    """The claim's headline quantity: the first substantial figure it states.

    News sentences lead with their main number ("Thirteen Palestinians have been
    killed", "Seven people including two children were killed"), so the first figure
    of size is the quantity the sentence is about, not a subsidiary one.
    """
    for n in claim.numbers:
        if num_category(n) == "count" and n["value"] < 3:
            continue
        return n
    return None


def num_categories(claim: Claim) -> set[str]:
    return {num_category(n) for n in claim.numbers}


class Corpus:
    """Corpus statistics separating story-level backdrop from sub-event detail.

    Entity importance is measured across *documents*, not claims: an entity named
    by every source (Trump, Canada, Gaza) cannot distinguish sub-events, however
    often it recurs in individual sentences.
    """

    def __init__(self, claims: list[Claim]):
        self.claims = claims
        self.n = max(1, len(claims))
        df: Counter = Counter()
        for c in claims:
            for t in content_set(strip_numbers(c.text)):
                df[t] += 1
        self.idf = {t: math.log((self.n + 1) / (v + 1)) + 1.0 for t, v in df.items()}

        by_source: dict[str, set[str]] = {}
        for c in claims:
            by_source.setdefault(c.source_id, set()).update(c.entities)
        n_sources = max(1, len(by_source))
        ent_src_df: Counter = Counter()
        for ents in by_source.values():
            for e in ents:
                ent_src_df[e] += 1
        self.topic_entities = {e for e, v in ent_src_df.items() if v > max(1, n_sources * 0.6)}

        self.lead_ids: dict[str, str] = {}
        for c in sorted(claims, key=lambda c: (-c.score, c.index)):
            self.lead_ids.setdefault(c.source_id, c.id)

    def distinctive_entities(self, claim: Claim) -> set[str]:
        topic_lower = {e.lower() for e in self.topic_entities}
        topic_words: set[str] = set()
        for e in self.topic_entities:
            topic_words.update(w.lower() for w in e.replace(",", " ").split())
        out: set[str] = set()
        for e in claim.entities:
            low = e.lower()
            if low in topic_lower:
                continue
            # "Gaza Strip" is the same backdrop as "Gaza"; a longer name that
            # contains a topic word is not a distinguishing subject.
            if {w.lower() for w in e.replace(",", " ").split()} & topic_words:
                continue
            out.add(e)
        return out

    def is_lead(self, claim: Claim) -> bool:
        return self.lead_ids.get(claim.source_id) == claim.id

    def plain_overlap(self, a: Claim, b: Claim) -> float:
        sa = content_set(strip_numbers(a.text))
        sb = content_set(strip_numbers(b.text))
        if not sa or not sb:
            return 0.0
        return len(sa & sb) / len(sa | sb)

    def weighted_overlap(self, a: Claim, b: Claim) -> float:
        ta = {t: self.idf.get(t, 1.0) for t in content_set(strip_numbers(a.text))}
        tb = {t: self.idf.get(t, 1.0) for t in content_set(strip_numbers(b.text))}
        if not ta or not tb:
            return 0.0
        shared = set(ta) & set(tb)
        if not shared:
            return 0.0
        inter = sum(min(ta[t], tb[t]) for t in shared)
        union = sum(ta.values()) + sum(tb.values()) - inter
        return inter / union if union else 0.0


def shared_figures(a: Claim, b: Claim, min_context: float = 0.25) -> list[str]:
    """Identical reported figures whose surrounding nouns also agree.

    Matching on the value alone is not enough: "seven people killed in Gaza City"
    and "seven soldiers killed in Gaza" share a number but not a fact. Small
    integers are ignored entirely -- "two children" recurs everywhere.
    """
    out: list[str] = []
    for na in a.numbers:
        for nb in b.numbers:
            if num_category(na) != num_category(nb):
                continue
            if num_category(na) == "count" and na["value"] < 5:
                continue
            if abs(na["value"] - nb["value"]) >= 1e-9:
                continue
            ca, cb = na["context"], nb["context"]
            if not ca or not cb:
                continue
            if len(ca & cb) / len(ca | cb) < min_context:
                continue
            label = na["raw"]
            if num_category(na) == "percent" and not label.endswith("%"):
                label = f"{label}%"
            if label not in out:
                out.append(label)
    return out


def figure_context_overlap(a: Claim, b: Claim) -> tuple[float, str, str]:
    """How strongly the nouns surrounding two claims' figures agree. This is what
    distinguishes '13 dead in the strikes' from '3 dead in a separate strike'."""
    best = (0.0, "", "")
    for na in a.numbers:
        for nb in b.numbers:
            if num_category(na) != num_category(nb):
                continue
            ca, cb = na["context"], nb["context"]
            if not ca or not cb:
                continue
            j = len(ca & cb) / len(ca | cb)
            if j > best[0]:
                best = (j, na["raw"], nb["raw"])
    return best


def pair_features(a: Claim, b: Claim, corpus: Corpus) -> tuple[float, list[str]]:
    """Alignment score plus the human-readable reasons behind it."""
    score = 0.0
    why: list[str] = []

    ga, gb = event_groups(a), event_groups(b)
    shared_groups = ga & gb
    informative = shared_groups - WEAK_GROUPS

    # Plain and idf-weighted overlap are both kept: idf suppresses story-wide
    # vocabulary, which is exactly the vocabulary two reports of the same event share.
    lex = max(corpus.weighted_overlap(a, b), corpus.plain_overlap(a, b))
    score += 0.50 * lex
    if lex >= 0.40:
        why.append("largely overlapping wording")

    da, db = corpus.distinctive_entities(a), corpus.distinctive_entities(b)
    shared_ent = da & db
    if shared_ent:
        score += 0.38
        why.append("same named subject: " + ", ".join(sorted(shared_ent)[:3]))
    elif da and db and not (corpus.is_lead(a) or corpus.is_lead(b)):
        score -= 0.12

    figs = shared_figures(a, b)
    if figs:
        score += 0.35
        why.append("cite the same figure (" + ", ".join(figs[:3]) + ")")

    if informative:
        score += 0.12
        if not why:
            why.append("same event type (" + ", ".join(sorted(GROUP_LABEL[g] for g in informative)) + ")")

    if num_categories(a) & num_categories(b):
        score += 0.08

    # Two outlets reporting a figure for the same event, with the same nouns around
    # it, are describing one measurable fact even when the numbers disagree -- and
    # disagreement is precisely what this tool must surface.
    ctx_ov, fig_a, fig_b = figure_context_overlap(a, b)
    if informative and (num_categories(a) & num_categories(b)) and ctx_ov >= 0.20:
        score += 0.32
        if fig_a and fig_b and fig_a != fig_b:
            why.insert(0, f"both report a figure for the same event ({fig_a} vs {fig_b})")
        elif not why:
            why.insert(0, "both report a figure for the same event")

    # Both outlets opening on the same thing is a reliable signal that they lead
    # with the same event, even when their figures disagree.
    if informative and corpus.is_lead(a) and corpus.is_lead(b):
        score += 0.30
        why.insert(0, "both outlets lead with this event")

    return score, why
