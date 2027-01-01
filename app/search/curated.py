"""The curated news collection and search scopes.

A curated entry says "this is a recognised news publisher worth searching". It
does not say the publisher is accurate, and it certainly does not say two entries
are independent of each other — Reuters copy republished by ten outlets is still
one source, which is what `normalize` is for.

The collection is data, not code: override the file path with
SYNTHESIS_CURATED_SOURCES_FILE, and drop domains with SYNTHESIS_EXCLUDE_DOMAINS.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DEFAULT_FILE = Path(__file__).with_name("curated_sources.json")

SCOPES = {
    "web": {
        "id": "web",
        "label": "Wider web",
        "description": ("Searches across the internet: news publications, independent "
                        "reporting and primary sources. No publisher is excluded for being "
                        "outside a list."),
        "filters_by_domain": False,
    },
    "curated": {
        "id": "curated",
        "label": "Curated news sources",
        "description": ("Searches only the recognised publishers in the curated collection. "
                        "Inclusion is not an endorsement of accuracy."),
        "filters_by_domain": True,
    },
}


@dataclass(frozen=True)
class CuratedSource:
    domain: str
    label: str
    category: str


@lru_cache(maxsize=1)
def _load() -> tuple[str, str, tuple[CuratedSource, ...]]:
    path = Path(os.environ.get("SYNTHESIS_CURATED_SOURCES_FILE", DEFAULT_FILE))
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        return ("Recognised news publishers", "The curated collection could not be loaded.", ())

    exclusions = exclusions_set()
    sources = []
    for row in raw.get("sources", []):
        domain = str(row.get("domain", "")).strip().lower()
        if not domain or domain in exclusions:
            continue
        sources.append(CuratedSource(
            domain=domain,
            label=str(row.get("label") or domain),
            category=str(row.get("category") or "Uncategorised"),
        ))
    return (str(raw.get("name") or "Curated collection"),
            str(raw.get("note") or ""),
            tuple(sources))


def exclusions_set() -> set[str]:
    raw = os.environ.get("SYNTHESIS_EXCLUDE_DOMAINS", "")
    return {d.strip().lower() for d in raw.split(",") if d.strip()}


def collection_name() -> str:
    return _load()[0]


def collection_note() -> str:
    return _load()[1]


def sources() -> tuple[CuratedSource, ...]:
    return _load()[2]


def match(domain: str) -> CuratedSource | None:
    """Exact match, then parent-domain match so news.sky.com hits sky.com."""
    domain = (domain or "").lower().lstrip(".")
    if domain.startswith("www."):
        domain = domain[4:]
    for src in sources():
        if domain == src.domain:
            return src
    for src in sources():
        if domain.endswith("." + src.domain):
            return src
    return None


def is_curated(domain: str) -> bool:
    return match(domain) is not None


def in_scope(domain: str, scope: str) -> bool:
    if exclusions_set() and domain.lower() in exclusions_set():
        return False
    if scope == "curated":
        return is_curated(domain)
    return True


def describe() -> dict:
    rows = sources()
    by_category: dict[str, list[dict]] = {}
    for src in rows:
        by_category.setdefault(src.category, []).append({"domain": src.domain, "label": src.label})
    return {
        "name": collection_name(),
        "note": collection_note(),
        "count": len(rows),
        "sources": [{"domain": s.domain, "label": s.label, "category": s.category} for s in rows],
        "by_category": by_category,
        "excluded_domains": sorted(exclusions_set()),
        "custom_file": bool(os.environ.get("SYNTHESIS_CURATED_SOURCES_FILE")),
    }


def scope_list() -> list[dict]:
    return [SCOPES["web"], SCOPES["curated"]]


def normalize_scope(scope: str | None) -> str:
    return "curated" if (scope or "").strip().lower() == "curated" else "web"
