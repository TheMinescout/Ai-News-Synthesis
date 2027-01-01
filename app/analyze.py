"""Pipeline: URLs in, a calibrated comparison out."""
from __future__ import annotations

import asyncio
from collections import Counter
from urllib.parse import urlparse

import httpx

from .align_feats import Corpus
from .bias import DISCLAIMER, assess_article, comparative_framing
from .claims import extract_claims
from .cluster import align
from .conflict import detect_conflicts
from .extract import load_document
from .models import SourceDoc
from .providers import get_provider
from .synthesis import (STATUS_TITLE, build_findings, confidence_label, coverage_matrix)
from .text import proper_nouns

MAX_URLS = 8
FETCH_CONCURRENCY = 4

# Overall certainty is capped by how many outlets were compared. Repetition inside
# one outlet cannot manufacture confidence; only independent corroboration can.
SOURCE_CAP = {0: 0.2, 1: 0.35, 2: 0.5, 3: 0.62, 4: 0.68}


def normalize_urls(raw: list[str]) -> tuple[list[str], list[dict]]:
    clean: list[str] = []
    rejected: list[dict] = []
    for item in raw:
        url = (item or "").strip()
        if not url:
            continue
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        parsed = urlparse(url)
        if not parsed.netloc or "." not in parsed.netloc:
            rejected.append({"url": item, "reason": "Not a valid web address."})
            continue
        if url not in clean:
            clean.append(url)
    if len(clean) > MAX_URLS:
        rejected.extend({"url": u, "reason": f"Over the {MAX_URLS}-URL limit."}
                        for u in clean[MAX_URLS:])
        clean = clean[:MAX_URLS]
    return clean, rejected


def _topic_label(docs: dict[str, SourceDoc], claims: list) -> str:
    counts: Counter = Counter()
    for doc in docs.values():
        for name in proper_nouns(doc.title or ""):
            counts[name] += 2
    for c in claims:
        for name in c.entities:
            counts[name] += 1
    if not counts:
        return "the supplied articles"
    ranked = [n for n, _ in counts.most_common(6)]
    return " / ".join(ranked[:2]) if len(ranked) >= 2 else ranked[0]


def _overall_certainty(findings, n_sources: int, n_conflicts: int) -> dict:
    if not findings:
        return {
            "score": 0.05, "label": "low", "settled": False,
            "statement": "No claims could be extracted, so nothing here is established.",
        }
    top = sorted(findings, key=lambda f: -f.confidence)[:6]
    mean = sum(f.confidence for f in top) / len(top)
    cap = SOURCE_CAP.get(min(n_sources, 4), 0.68)
    # A detected disagreement lowers how settled the story is overall, so it pulls
    # the headline number down rather than sitting beside a confidently-worded summary.
    mean -= min(0.12, 0.06 * n_conflicts)
    score = round(max(0.05, min(cap, mean)), 3)
    established = [f for f in findings if f.status == "established"]
    contested = [f for f in findings if f.status == "contested"]

    if established:
        statement = (
            f"{len(established)} point(s) are reported consistently by three or more outlets. "
            "That is corroboration within this set of sources, not verification."
        )
        if contested:
            statement += (" The same sources nevertheless disagree on at least one detail, "
                          "so the overall picture is not settled.")
    elif contested:
        statement = (
            "No point is corroborated by three or more outlets, and the sources disagree on at "
            "least one detail. Treat the account as unresolved."
        )
    else:
        statement = (
            "Nothing here is corroborated by three or more outlets. Every point rests on one or "
            "two sources, so none of it should be treated as settled."
        )
    if n_sources < 2:
        statement += " A single source cannot be corroborated at all."

    return {"score": score, "label": confidence_label(score),
            "settled": bool(established) and not contested, "statement": statement}


def _limits(docs: dict[str, SourceDoc], failures: list[dict], findings, n_conflicts: int) -> list[str]:
    out = [
        "Only the URLs supplied were compared. Outlets you did not add are invisible to this, "
        "so an apparent consensus may only mean a narrow source set.",
        "This tool holds no editorial-lean ratings, so it cannot verify that the sources span "
        "the political spectrum. Cross-spectrum corroboration is unconfirmed.",
        DISCLAIMER,
        "Claims are chosen by rule-based sentence selection, so a detail that matters to you may "
        "not appear. Absence here is not evidence of absence in the article.",
    ]
    if failures:
        out.insert(0, f"{len(failures)} of {len(docs) + len(failures)} URLs could not be read, "
                      "so the comparison rests on an incomplete set.")
    if len(docs) < 3:
        out.append("Fewer than three sources were compared, which caps how much can be "
                   "corroborated and is reflected in the confidence ceiling.")
    if n_conflicts:
        out.append("Conflicting figures are reported as each outlet stated them. This tool does "
                   "not decide which figure is correct.")
    return out


async def analyze(raw_urls: list[str], include_text: bool = False) -> dict:
    urls, rejected = normalize_urls(raw_urls)
    if not urls:
        return {
            "ok": False,
            "error": "No usable URLs were supplied.",
            "rejected": rejected,
            "sources": [], "findings": [], "narrative": None,
        }

    provider = get_provider()
    limits = httpx.Limits(max_connections=FETCH_CONCURRENCY, max_keepalive_connections=2)
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=10.0),
                                 limits=limits, http2=False) as client:
        sem = asyncio.Semaphore(FETCH_CONCURRENCY)

        async def one(idx: int, url: str):
            async with sem:
                doc_id = f"S{idx + 1}"
                return await load_document(client, doc_id, url)

        results = await asyncio.gather(*(one(i, u) for i, u in enumerate(urls)))

    docs: dict[str, SourceDoc] = {}
    failures: list[dict] = []
    for doc, _text in results:
        if doc.ok:
            docs[doc.id] = doc
        else:
            failures.append({"url": doc.url, "domain": doc.domain, "name": doc.name,
                             "kind": doc.error_kind, "reason": doc.error})

    if not docs:
        return {
            "ok": False,
            "error": ("None of the supplied URLs could be read. Publishers commonly block "
                      "automated access to article pages."),
            "rejected": rejected + failures,
            "sources": [], "findings": [], "narrative": None,
            "runtime": {"provider": provider.name, "provider_available": provider.available},
        }

    claims = []
    for doc in docs.values():
        claims.extend(extract_claims(doc.id, doc.text))

    corpus = Corpus(claims)
    clusters = align(claims)
    conflicts = detect_conflicts(claims)
    findings = build_findings(claims, clusters, conflicts, docs, corpus=corpus)
    coverage = coverage_matrix(clusters, docs)

    article_bias = {sid: assess_article(doc) for sid, doc in docs.items()}
    framing = comparative_framing(docs, article_bias, claims)

    enrichment = await provider.enrich(docs, claims, findings)
    topic = _topic_label(docs, claims)

    certainty = _overall_certainty(findings, len(docs), len(conflicts))
    limit_notes = _limits(docs, failures, findings, len(conflicts))

    by_status: dict[str, list[dict]] = {}
    for f in findings:
        by_status.setdefault(f.status, []).append(_finding_payload(f, docs))

    narrative = {
        "topic": topic,
        "title": f"{topic}: {len(docs)} source{'s' if len(docs) != 1 else ''} compared",
        "sections": [
            {"kind": kind, "title": STATUS_TITLE[kind], "items": by_status.get(kind, [])}
            for kind in ("contested", "established", "corroborated", "opinion", "single_source")
            if by_status.get(kind)
        ],
        "certainty": certainty,
        "limits": limit_notes,
    }

    return {
        "ok": True,
        "rejected": rejected + failures,
        "topic": topic,
        "sources": [_source_payload(doc, article_bias[sid]) for sid, doc in docs.items()],
        "findings": [_finding_payload(f, docs) for f in findings],
        "counts": {
            "sources": len(docs),
            "claims": len(claims),
            "conflicts": len(conflicts),
            "by_status": {k: len(v) for k, v in by_status.items()},
        },
        "coverage": coverage,
        "framing": framing,
        "narrative": narrative,
        "runtime": {
            "provider": provider.name,
            "provider_available": provider.available,
            "enrichment": enrichment,
        },
    }


def _finding_payload(f, docs: dict[str, SourceDoc]) -> dict:
    return {
        "id": f.id,
        "status": f.status,
        "status_title": STATUS_TITLE.get(f.status, f.status),
        "claim": f.claim,
        "plain_claim": f.quotes[0]["text"] if f.quotes else f.claim,
        "sources": [
            {"id": s, "name": f.source_names[i] if i < len(f.source_names) else s,
             "url": docs[s].url if s in docs else None}
            for i, s in enumerate(f.sources)
        ],
        "confidence": f.confidence,
        "confidence_label": f.confidence_label,
        "status_reason": f.status_reason,
        "quotes": f.quotes,
        "caveats": f.caveats,
        "alignment_reasons": f.alignment_reasons,
        "conflicts": [
            {"kind": c.kind, "detail": c.detail,
             "source_a": c.source_a, "source_b": c.source_b,
             "source_a_name": docs[c.source_a].name if c.source_a in docs else c.source_a,
             "source_b_name": docs[c.source_b].name if c.source_b in docs else c.source_b,
             "value_a": c.value_a, "value_b": c.value_b,
             "claim_a": c.claim_a, "claim_b": c.claim_b}
            for c in f.conflicts
        ],
    }


def _source_payload(doc: SourceDoc, bias) -> dict:
    return {
        "id": doc.id,
        "name": doc.name,
        "domain": doc.domain,
        "url": doc.url,
        "title": doc.title,
        "published": doc.published,
        "word_count": doc.word_count,
        "bias": {
            "level": bias.level,
            "stance": bias.stance,
            "stance_confidence": bias.stance_confidence,
            "stance_basis": bias.stance_basis,
            "disclaimer": bias.disclaimer,
            "dimensions": [
                {"key": d.key, "label": d.label, "value": d.value, "score": d.score,
                 "confidence": d.confidence, "evidence": d.evidence, "note": d.note}
                for d in bias.dimensions
            ],
        },
    }
