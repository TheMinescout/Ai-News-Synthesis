"""Framing and sourcing analysis, with every judgement traceable to matched text.

Deliberate design constraints:

* This module never emits a left/right label. Inferring political direction from
  vocabulary alone is unfalsifiable, so it is refused rather than faked. What it
  does instead is measure observable properties of the text, and when several
  outlets are compared, describe each source's framing *relative to the others*.
* Emotional intensity is measured only in the outlet's own voice. Text inside
  quotation marks is excluded, because quoting an inflammatory speaker is not the
  same as adopting their language.
* Nothing here is a measure of factual accuracy. A source can be intense and
  accurate, or calm and wrong.
"""
from __future__ import annotations

import re
from collections import Counter

from .models import BiasAssessment, BiasDimension, Claim, SourceDoc
from .text import EVENTIVE, attribution_ratio, has_explicit_agent, hedge_ratio, split_sentences

LOADED = {
    "slam": 2, "slams": 2, "slammed": 2, "blast": 2, "blasts": 2, "blasted": 2,
    "hammer": 2, "hammered": 2, "savage": 2, "savaged": 2, "rip": 2, "ripped": 2,
    "lambast": 2, "lambasted": 2, "lash": 2, "lashed": 2,
    "rage": 2, "raging": 2, "fury": 2, "chaos": 2, "mayhem": 2, "turmoil": 2,
    "crisis": 1, "catastrophe": 2, "catastrophic": 2, "disaster": 2, "disastrous": 2,
    "carnage": 3, "massacre": 3, "slaughter": 3, "bloodbath": 3,
    "genocidal": 3, "genocide": 3, "atrocity": 3, "atrocities": 3,
    "ethnic cleansing": 3, "war crime": 3, "war crimes": 3, "exterminate": 3,
    "annihilate": 3, "obliterate": 2, "pulverise": 2, "pulverize": 2,
    "brutal": 2, "brutality": 2, "barbaric": 3, "heinous": 3, "horrific": 2,
    "horrifying": 2, "appalling": 2, "devastating": 2, "grim": 2, "dire": 2,
    "shocking": 2, "staggering": 2, "stunning": 2, "bombshell": 2,
    "outrageous": 2, "shameful": 2, "disgraceful": 2, "unacceptable": 1,
    "ruthless": 2, "hardline": 1, "extremist": 1, "radical": 1, "regime": 1,
    "propaganda": 2, "hoax": 2, "corrupt": 1, "scandal": 1,
    "unprecedented": 1, "historic": 1, "triumphant": 1, "heroic": 1, "brave": 1,
    "thug": 2, "mob": 1, "desperate": 1, "alarming": 1, "furious": 2, "outcry": 1,
    "backlash": 1, "feud": 1, "tirade": 2, "excoriated": 2,
    "spiralling": 2, "spiraling": 2, "plunge": 1, "plummet": 1,
}

_QUOTED = re.compile(r'"[^"]*"|\u201c[^\u201d]*\u201d')

STANCE_UNKNOWN_REASON = (
    "This tool does not infer a left/right position from vocabulary alone: that claim "
    "cannot be checked, so it is not made. Comparative framing measurements are shown "
    "when two or more outlets are analysed together."
)

DISCLAIMER = (
    "Framing and sourcing are not measures of accuracy. An outlet can write in charged "
    "language and report accurately, or write calmly and report inaccurately."
)


def _own_voice(text: str) -> str:
    return _QUOTED.sub(" ", text)


def _loaded_hits(text: str) -> list[tuple[str, int]]:
    own = _own_voice(text).lower()
    hits: Counter = Counter()
    for term, weight in LOADED.items():
        if re.search(r"\b" + re.escape(term) + r"\b", own):
            hits[term] = weight
    return sorted(hits.items(), key=lambda kv: -kv[1])


def _intensity(text: str) -> tuple[float, list[dict]]:
    own = _own_voice(text)
    words = max(1, len(own.split()))
    hits = _loaded_hits(text)
    per_1000 = sum(w for _, w in hits) / words * 1000
    score = min(1.0, per_1000 / 12.0)
    evidence = [{"term": t, "weight": w, "kind": "loaded-language"} for t, w in hits[:8]]
    return score, evidence


def _sourcing(text: str) -> tuple[float, list[dict]]:
    attributed, total = attribution_ratio(text)
    if not total:
        return 0.0, []
    evidence = []
    for sent in split_sentences(text):
        if len(evidence) >= 5:
            break
        if re.search(r"\b(according to|said|says|told|reported|confirmed)\b", sent, re.I):
            evidence.append({"term": sent.strip()[:180], "kind": "attribution"})
    return attributed / total, evidence


def _agency(text: str) -> tuple[float, list[dict]]:
    sents = [s for s in split_sentences(text) if EVENTIVE.search(s)]
    if not sents:
        return 0.0, []
    named = [s for s in sents if has_explicit_agent(s)]
    evidence = [{"term": s.strip()[:180], "kind": "names-the-actor"} for s in named[:3]]
    evidence += [{"term": s.strip()[:180], "kind": "no-named-actor"}
                 for s in sents if not has_explicit_agent(s)][:2]
    return len(named) / len(sents), evidence


def _headline_emphasis(title: str, body: str) -> tuple[float, list[dict]]:
    if not title:
        return 0.0, []
    head_hits = sum(w for _, w in _loaded_hits(title))
    body_hits = sum(w for _, w in _loaded_hits(body))
    body_words = max(1, len(body.split()))
    expected = body_hits / body_words * max(8, len(title.split()))
    score = max(0.0, min(1.0, (head_hits - expected) / 6.0))
    evidence = [{"term": t, "weight": w, "kind": "headline-loaded-language"}
                for t, w in _loaded_hits(title)[:5]]
    return score, evidence


def _level(score: float, low: float, high: float, low_s: str, mid: str, high_s: str) -> str:
    if score < low:
        return low_s
    if score < high:
        return mid
    return high_s


def assess_article(doc: SourceDoc) -> BiasAssessment:
    intensity, int_ev = _intensity(doc.text)
    sourcing, src_ev = _sourcing(doc.text)
    agency, agency_ev = _agency(doc.text)
    head, head_ev = _headline_emphasis(doc.title, doc.text)
    hedges = hedge_ratio(doc.text)

    words = max(1, len(doc.text.split()))
    n_sents = max(1, len(split_sentences(doc.text)))
    base_conf = "moderate" if words < 350 else "good"

    dims = [
        BiasDimension(
            key="intensity", label="Rhetorical intensity",
            value=_level(intensity, 0.25, 0.55, "measured", "somewhat charged", "charged"),
            score=round(intensity, 3), confidence=base_conf if int_ev else "low",
            evidence=int_ev,
            note="Weighted count of emotive or dramatising terms in the outlet's own voice, "
                 "excluding quoted speech. Not a measure of accuracy, and the lexicon is "
                 "finite: charged wording it does not list will score low."),
        BiasDimension(
            key="sourcing", label="Sourcing transparency",
            value=_level(sourcing, 0.25, 0.55, "often unattributed", "mixed attribution",
                         "mostly attributed"),
            score=round(sourcing, 3), confidence=base_conf, evidence=src_ev,
            note=f"{n_sents} sentences; the share that attribute claims to a named source."),
        BiasDimension(
            key="agency", label="Naming the actor",
            value=_level(agency, 0.35, 0.65, "often agentless", "mixed",
                         "usually names the actor"),
            score=round(agency, 3), confidence=base_conf if agency_ev else "low",
            evidence=agency_ev,
            note="Passive, agentless constructions ('were killed') can obscure who acted. "
                 "Both styles appear in careful reporting."),
        BiasDimension(
            key="headline", label="Headline emphasis",
            value=_level(head, 0.2, 0.5, "consistent with body",
                         "slightly stronger than body", "markedly stronger than body"),
            score=round(head, 3), confidence="moderate" if doc.title else "low",
            evidence=head_ev,
            note="Whether the headline uses more charged language than the article body."),
        BiasDimension(
            key="hedging", label="Hedging density",
            value=_level(hedges, 0.08, 0.25, "assertive", "partly hedged", "heavily hedged"),
            score=round(hedges, 3), confidence=base_conf, evidence=[],
            note="Apparent caution, not necessarily care: hedging can also mark claims the "
                 "outlet has not verified."),
    ]

    return BiasAssessment(
        level="article", subject=doc.name, sample_size=1, dimensions=dims,
        stance=None, stance_confidence="unknown", stance_basis=STANCE_UNKNOWN_REASON,
        disclaimer=DISCLAIMER,
    )


def comparative_framing(docs: dict[str, SourceDoc],
                        article_biases: dict[str, BiasAssessment],
                        claims: list[Claim]) -> list[dict]:
    """Descriptive, relative framing observations across the analysed set.

    States only what was measured, and only relative to the other outlets present.
    """
    if len(docs) < 2:
        return []

    series = {sid: {d.key: (d.score or 0.0) for d in b.dimensions}
              for sid, b in article_biases.items()}

    observations: list[dict] = []
    for sid in docs:
        others = [s for s in series if s != sid]
        if not others:
            continue
        notes: list[dict] = []
        for key, label, high_txt, low_txt in (
            ("intensity", "rhetorical intensity",
             "more charged language than the comparison set",
             "less charged language than the comparison set"),
            ("agency", "naming of actors",
             "names the actor more often than the comparison set",
             "names the actor less often than the comparison set"),
            ("sourcing", "attribution",
             "attributes claims to sources more often than the comparison set",
             "attributes claims to sources less often than the comparison set"),
        ):
            mine = series[sid].get(key, 0.0)
            theirs = sum(series[o].get(key, 0.0) for o in others) / len(others)
            delta = mine - theirs
            if abs(delta) >= 0.12:
                notes.append({
                    "dimension": label,
                    "direction": "higher" if delta > 0 else "lower",
                    "text": high_txt if delta > 0 else low_txt,
                    "value": round(mine, 3),
                    "comparison_mean": round(theirs, 3),
                    "delta": round(delta, 3),
                })
            elif abs(delta) < 0.05:
                notes.append({
                    "dimension": label,
                    "direction": "similar",
                    "text": f"similar {label} to the comparison set",
                    "value": round(mine, 3),
                    "comparison_mean": round(theirs, 3),
                    "delta": round(delta, 3),
                })
        observations.append({
            "source": sid,
            "source_name": docs[sid].name,
            "observations": notes,
            "basis": "Measured against the other outlets in this comparison only. "
                     "Not a political classification.",
        })
    return observations


def source_profile_dims(rows: list[dict]) -> list[BiasDimension]:
    """Aggregate stored per-article measurements into an outlet-level profile."""
    if not rows:
        return []
    keys = [("intensity", "Rhetorical intensity"), ("sourcing", "Sourcing transparency"),
            ("agency", "Naming the actor"), ("headline", "Headline emphasis"),
            ("hedging", "Hedging density")]
    dims: list[BiasDimension] = []
    for key, label in keys:
        vals = [r[key] for r in rows if r.get(key) is not None]
        if not vals:
            continue
        mean = sum(vals) / len(vals)
        spread = (sum((v - mean) ** 2 for v in vals) / len(vals)) ** 0.5
        confidence = "low" if len(vals) < 3 else ("moderate" if len(vals) < 8 else "good")
        dims.append(BiasDimension(
            key=key, label=label, value=f"mean {mean:.2f} across {len(vals)} articles",
            score=round(mean, 3), confidence=confidence,
            evidence=[{"term": f"observed range {min(vals):.2f}-{max(vals):.2f}, sd {spread:.2f}",
                       "kind": "aggregate"}],
            note=f"Based on {len(vals)} article(s) this tool has analysed from this outlet, "
                 f"not a characterisation of the outlet as a whole.",
        ))
    return dims
