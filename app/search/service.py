"""Search orchestration: provider in, ranked and deduplicated stories out.

Search never produces an analysis. It produces candidate articles, and the
existing pipeline in app.analyze handles everything after selection. That is why
the two entry points (search and URL paste) cannot drift apart.
"""
from __future__ import annotations

from datetime import datetime, timezone

import httpx

from . import curated
from .base import SearchError, SearchProvider
from .normalize import (Row, deduplicate, diversify, filter_by_date, independent_count,
                        is_aggregator, paginate, rank, relevance_label)

MAX_PAGE_SIZE = 50
DEFAULT_PAGE_SIZE = 20
OVERFETCH = 3


def _date_display(value: datetime | None) -> str | None:
    return value.strftime("%d %b %Y") if value else None


def _row_payload(row, index: int) -> dict:
    res = row.result
    curated_src = curated.match(res.domain)
    return {
        "id": f"R{index + 1}",
        "title": res.title,
        "url": res.url,
        "domain": res.domain,
        "publisher": curated_src.label if curated_src else res.publisher,
        "published": res.published.isoformat() if res.published else None,
        "published_display": _date_display(res.published),
        "date_unknown": row.date_unknown,
        "description": res.description[:320],
        "relevance": row.relevance,
        "relevance_label": relevance_label(row.relevance),
        "is_aggregator": is_aggregator(res.domain),
        "curated": bool(curated_src),
        "curated_category": curated_src.category if curated_src else None,
        "provider": res.provider,
        "syndication": {
            "wire": row.wire,
            "independent_sources": independent_count(row),
            "also_reported_by": row.also_reported_by,
        },
    }


def _notes(scope: str, days: int | None, stats: dict, rows: list[Row],
           dropped_scope: int, dropped_date: int) -> list[str]:
    notes = []
    copies = stats["syndicated_copies_collapsed"] + stats["duplicate_urls_collapsed"]
    if copies:
        notes.append(f"{copies} duplicate or syndicated copies were collapsed into the "
                     f"stories shown. Republished wire copy is not independent reporting.")
    if dropped_scope:
        notes.append(f"{dropped_scope} results were outside the curated collection and are hidden.")
    if dropped_date:
        notes.append(f"{dropped_date} results fell outside the {days}-day window.")
    unknown = sum(1 for r in rows if r.date_unknown)
    if unknown:
        notes.append(f"{unknown} results have no publication date; they are kept but marked, "
                     f"so a date filter never silently hides them.")
    if any(r.wire for r in rows):
        notes.append("Some stories are marked as wire copy. Several outlets carrying one wire "
                     "story is one source, not several.")
    if scope == "curated":
        notes.append("The curated collection lists recognised publishers. Membership is not a "
                     "judgement that their reporting is accurate or independent.")
    return notes


async def run_search(
    query: str,
    *,
    scope: str = "web",
    days: int | None = None,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    provider: SearchProvider | None = None,
    client: httpx.AsyncClient | None = None,
) -> dict:
    from . import resolve_provider

    query = (query or "").strip()
    scope = curated.normalize_scope(scope)
    page = max(1, page)
    page_size = max(1, min(page_size, MAX_PAGE_SIZE))

    provider = provider or resolve_provider()
    usable, reason = provider.availability()

    base = {
        "query": query,
        "scope": scope,
        "scope_label": curated.SCOPES[scope]["label"],
        "provider": provider.describe(),
        "search_available": usable,
    }

    if not query:
        return {**base, "ok": False, "error": "Enter a topic, question, event, person or organisation.",
                "error_kind": "query_required", "results": [], "counts": {}}
    if not usable:
        return {**base, "ok": False, "error": reason, "error_kind": "not_configured",
                "results": [], "counts": {}}

    try:
        raw = await provider.search(
            query, limit=page_size * OVERFETCH, days=days, client=client,
        )
    except SearchError as exc:
        return {**base, "ok": False, "error": exc.message, "error_kind": exc.kind,
                "results": [], "counts": {}}

    rows, stats = deduplicate(raw)

    scoped = []
    dropped_scope = 0
    for row in rows:
        if curated.in_scope(row.domain, scope):
            scoped.append(row)
        else:
            dropped_scope += 1

    scoped, dropped_date = filter_by_date(scoped, days)
    scoped = rank(scoped, query)
    scoped = diversify(scoped)
    window, has_more = paginate(scoped, page, page_size)

    return {
        **base,
        "ok": True,
        "results": [_row_payload(row, i) for i, row in enumerate(window)],
        "counts": {
            "returned": len(window),
            "matched": len(scoped),
            "raw_results": len(raw),
            "duplicate_urls_collapsed": stats["duplicate_urls_collapsed"],
            "syndicated_copies_collapsed": stats["syndicated_copies_collapsed"],
            "out_of_scope": dropped_scope,
            "out_of_date_window": dropped_date,
        },
        "page": page,
        "page_size": page_size,
        "has_more": has_more,
        "days": days,
        "notes": _notes(scope, days, stats, window, dropped_scope, dropped_date),
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def sources_payload() -> dict:
    from . import availability_summary

    summary = availability_summary()
    return {
        "scopes": curated.scope_list(),
        "curated": curated.describe(),
        "search": summary,
        "workflow": ["Search", "Discover", "Select", "Investigate", "Compare", "Synthesize"],
    }
