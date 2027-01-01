"""Claim extraction. Selects checkable, factual assertions from article prose."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .models import Claim
from .text import (ATTRIBUTION, EVENTIVE, HEDGE, content_set, extract_numbers,
                   has_explicit_agent, proper_nouns, split_sentences, tokens)

BOILERPLATE = re.compile(
    r"(subscribe|sign up|newsletter|all rights reserved|read more|click here|copyright|"
    r"follow us|share this|advertis|getty images|ap photo|reuters/|photo:|image caption|"
    r"download the|listen to|watch:|this video|related topics|more on this story|"
    r"terms of service|privacy policy|cookie|skip to content|published\b|last updated)",
    re.I)

OPINION = re.compile(
    r"\b(should|must|ought|i think|we believe|in my view|arguably|shameful|outrageous|"
    r"disgraceful|absurd|brilliant|pathetic|clearly|obviously|of course|unacceptable|"
    r"deserves?|condemn(s|ed)?|praise[sd]?|slam(s|med)?|blast(s|ed)?|hail(s|ed)?)\b", re.I)

_QUOTE_CHARS = ('"', "\u201c")


@dataclass
class ClaimConfig:
    per_source: int = 10
    min_chars: int = 45
    max_chars: int = 420
    min_content_tokens: int = 5


def _is_quote_only(sentence: str) -> bool:
    if not sentence.startswith(_QUOTE_CHARS):
        return False
    return sentence.count('"') + sentence.count("\u201c") + sentence.count("\u201d") >= 2 and len(sentence) < 220


def _score(sentence: str, index: int, numbers: list[dict], entities: set[str]) -> float:
    s = 0.0
    s += min(len(sentence) / 200.0, 1.0) * 0.14
    if numbers:
        s += 0.18
    if EVENTIVE.search(sentence):
        s += 0.15
    attributed = bool(ATTRIBUTION.search(sentence))
    if attributed:
        s += 0.12
    if entities:
        s += 0.07
    s += max(0.0, 0.24 - 0.025 * index)
    if HEDGE.search(sentence):
        s -= 0.13
    if OPINION.search(sentence):
        s -= 0.10
    if re.search(r"\b(he|she|they|we|i)\b", sentence):
        s -= 0.05
    return max(0.0, s)


def extract_claims(doc_id: str, text: str, cfg: ClaimConfig | None = None) -> list[Claim]:
    cfg = cfg or ClaimConfig()
    sentences = split_sentences(text)
    ents = proper_nouns(text)
    candidates: list[Claim] = []
    for i, sent in enumerate(sentences):
        if not (cfg.min_chars <= len(sent) <= cfg.max_chars):
            continue
        if sent.rstrip().endswith("?"):
            continue
        if BOILERPLATE.search(sent):
            continue
        if _is_quote_only(sent):
            continue
        toks = tokens(sent)
        if len(toks) < cfg.min_content_tokens:
            continue
        if re.fullmatch(r"[^a-z]*", sent):
            continue
        numbers = extract_numbers(sent)
        sent_ents = {e for e in ents if e in sent}
        claim = Claim(
            id=f"{doc_id}-c{i}",
            source_id=doc_id,
            text=sent.strip(),
            index=i,
            score=_score(sent, i, numbers, sent_ents),
            numbers=[n for n in numbers if n["value"] >= 1],
            attributed=bool(ATTRIBUTION.search(sent)),
            hedged=bool(HEDGE.search(sent)),
            opinion=bool(OPINION.search(sent)),
            has_agent=has_explicit_agent(sent),
            entities=sorted(sent_ents),
            content=content_set(sent),
        )
        candidates.append(claim)

    candidates.sort(key=lambda c: (-c.score, c.index))
    kept: list[Claim] = []
    for cand in candidates:
        if any(_near_duplicate(cand, k) for k in kept):
            continue
        kept.append(cand)
        if len(kept) >= cfg.per_source:
            break
    kept.sort(key=lambda c: c.index)
    return kept


def _near_duplicate(a: Claim, b: Claim) -> bool:
    if not a.content or not b.content:
        return False
    overlap = len(a.content & b.content) / len(a.content | b.content)
    return overlap >= 0.72
