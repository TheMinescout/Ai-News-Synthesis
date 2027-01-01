"""Detect where sources disagree about the same thing.

Detection runs over every cross-source pair rather than within alignment clusters:
two outlets can report the same quantity in sentences worded too differently to
cluster, and that disagreement is exactly what must not be lost.

Every conflict keeps both original sentences so the reader sees the disagreement
itself rather than a verdict about it.
"""
from __future__ import annotations

import re

from .align_feats import event_groups, num_category, primary_figure
from .models import Claim, Conflict
from .text import NEGATIONS, jaccard, tokens

OPPOSITIONS = [
    ("rais", "cut"), ("rais", "lower"), ("increas", "decreas"), ("approv", "reject"),
    ("pass", "fail"), ("support", "oppos"), ("condemn", "prais"), ("confirm", "deni"),
    ("ban", "allow"), ("win", "lose"), ("expand", "shrink"), ("halt", "resum"),
]

MONTHS = ("january|february|march|april|may|june|july|august|september|october|"
          "november|december")
WEEKDAYS = "monday|tuesday|wednesday|thursday|friday|saturday|sunday"
_DATE = re.compile(r"\b(" + MONTHS + r"|" + WEEKDAYS + r")\b", re.I)

MIN_FIGURE_OVERLAP = 0.22
# Percentages and large magnitudes are dense in economic coverage, so two of them
# agreeing on surrounding nouns is weak evidence. Casualty-style counts are rarer
# and far more diagnostic.
MIN_OVERLAP_BY_CATEGORY = {"count": 0.22, "percent": 0.42, "magnitude": 0.42}


def _negated(text: str) -> int:
    return len(set(re.findall(r"[a-z']+", text.lower())) & NEGATIONS)


def _fmt(n: dict) -> str:
    """Render a reported figure consistently, so 'Thirteen' and '17' do not sit
    side by side as if they were different kinds of number."""
    value = n["value"]
    category = num_category(n)
    if category == "percent":
        return f"{value:g}%"
    if category == "magnitude":
        return f"{value:g} {n.get('unit') or ''}".strip()
    return f"{value:g}"


def _figure_conflict(a: Claim, b: Claim) -> tuple[float, dict, dict] | None:
    """Compare the two claims' leading quantities.

    Comparing every number against every other produced nonsense such as
    "two (children) vs seven (people)"; only a sentence's main figure is a
    candidate for a like-for-like disagreement.
    """
    na, nb = primary_figure(a), primary_figure(b)
    if not na or not nb or num_category(na) != num_category(nb):
        return None
    ca, cb = na["context"], nb["context"]
    if not ca or not cb:
        return None
    ov = len(ca & cb) / len(ca | cb)
    need = MIN_OVERLAP_BY_CATEGORY.get(num_category(na), 0.30)
    if ov < need or abs(na["value"] - nb["value"]) < 1e-9:
        return None
    return ov, na, nb


def detect_conflicts(claims: list[Claim], limit: int = 12) -> list[Conflict]:
    scored: list[tuple[float, Conflict]] = []
    soft: list[Conflict] = []

    for i in range(len(claims)):
        for j in range(i + 1, len(claims)):
            a, b = claims[i], claims[j]
            if a.source_id == b.source_id:
                continue

            fig = _figure_conflict(a, b)
            if fig:
                ov, na, nb = fig
                scored.append((ov, Conflict(
                    kind="numeric", source_a=a.source_id, source_b=b.source_id,
                    claim_a=a.text, claim_b=b.text,
                    claim_a_id=a.id, claim_b_id=b.id,
                    value_a=_fmt(na), value_b=_fmt(nb),
                    detail=("The two reports give different figures for the same "
                            f"quantity: {_fmt(na)} and {_fmt(nb)}."),
                )))
                continue

            shared = jaccard(a.content, b.content)
            if shared >= 0.45 and ((_negated(a.text) == 0) != (_negated(b.text) == 0)):
                soft.append(Conflict(
                    kind="negation", source_a=a.source_id, source_b=b.source_id,
                    claim_a=a.text, claim_b=b.text,
                    claim_a_id=a.id, claim_b_id=b.id,
                    detail="One account negates what the other asserts.",
                ))
                continue

            if shared >= 0.45 and event_groups(a) & event_groups(b):
                ta, tb = set(tokens(a.text)), set(tokens(b.text))
                # Require each claim to carry only its own side of the pair: a sentence
                # that says "raised tariffs and cut output" is not contradicting one
                # that says "cut output".
                hit = next(((x, y) for x, y in OPPOSITIONS
                            if (x in ta and y not in ta) and (y in tb and x not in tb)), None)
                if hit:
                    soft.append(Conflict(
                        kind="opposition", source_a=a.source_id, source_b=b.source_id,
                        claim_a=a.text, claim_b=b.text,
                        claim_a_id=a.id, claim_b_id=b.id,
                        value_a=hit[0], value_b=hit[1],
                        detail="The two accounts describe opposite directions of change.",
                    ))
                    continue

            if shared >= 0.42:
                da = {m.lower() for m in _DATE.findall(a.text)}
                db = {m.lower() for m in _DATE.findall(b.text)}
                if da and db and not (da & db):
                    soft.append(Conflict(
                        kind="timing", source_a=a.source_id, source_b=b.source_id,
                        claim_a=a.text, claim_b=b.text,
                        claim_a_id=a.id, claim_b_id=b.id,
                        value_a=", ".join(sorted(da)), value_b=", ".join(sorted(db)),
                        detail="The accounts attach different dates to similar events.",
                    ))

    scored.sort(key=lambda t: -t[0])
    out = [c for _, c in scored[:limit]]
    seen: set[frozenset[str]] = {frozenset((c.claim_a_id, c.claim_b_id)) for c in out}
    for c in soft:
        key = frozenset((c.claim_a_id, c.claim_b_id))
        if key in seen or len(out) >= limit:
            continue
        seen.add(key)
        out.append(c)
    return out
