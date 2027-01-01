"""Turning a provider's flat result list into something honest.

Three jobs:

1. Collapse copies. Ten outlets republishing one wire story is one story with ten
   hosts, not ten confirmations. Results are grouped and the group records who
   else carried it, so the UI can say "also reported by" instead of inflating a
   source count.
2. Order by relevance to the actual query, not by whatever the provider felt like.
3. Keep one publisher from filling the page, because a diversity of hosts is not
   the same as a diversity of reporting — but it is still better than nothing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .base import SearchResult

STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "in", "on", "to", "for", "with", "by", "at",
    "from", "as", "is", "are", "was", "were", "be", "been", "it", "its", "this", "that",
    "these", "those", "how", "why", "what", "when", "where", "who", "which", "will",
    "would", "can", "could", "should", "has", "have", "had", "not", "but", "about",
    "into", "over", "after", "before", "than", "then", "there", "their", "his", "her",
}

# Hosts that republish other people's reporting. Useful to read, useless as
# independent corroboration, so they are marked rather than hidden.
AGGREGATORS = {
    "msn.com", "aol.com", "aol.co.uk", "yahoo.com", "news.yahoo.com", "flipboard.com",
    "newsnow.co.uk", "smartnews.com", "apple.news", "news.google.com", "bing.com",
    "feedburner.com", "headlines.yahoo.co.jp", "inkl.com", "biztoc.com", "ground.news",
    "newsbreak.com", "upday.com", "spike.news",
}

WIRE_PATTERNS = [
    (re.compile(r"\((reuters|ap|afp|associated press|bloomberg|dpa|efe|ansa|kyodo)\)", re.I), None),
    (re.compile(r"\b(reuters|associated press|afp)\b\s*[-–—]\s*", re.I), None),
]
WIRE_NAMES = {
    "reuters": "Reuters", "ap": "Associated Press", "associated press": "Associated Press",
    "afp": "AFP", "bloomberg": "Bloomberg", "dpa": "DPA", "efe": "EFE",
    "ansa": "ANSA", "kyodo": "Kyodo",
}

PUBLISHER_SUFFIX = re.compile(r"\s+[-–—|:]\s+[^-–—|:]{2,40}$")


@dataclass
class Row:
    """One story after deduplication, carrying its own provenance."""

    result: SearchResult
    relevance: float = 0.0
    also_reported_by: list[dict] = field(default_factory=list)
    wire: str | None = None
    date_unknown: bool = False

    @property
    def domain(self) -> str:
        return self.result.domain


def tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9']+", (text or "").lower())
    return {w for w in words if len(w) > 2 and w not in STOPWORDS}


def title_key(title: str) -> str:
    text = PUBLISHER_SUFFIX.sub("", (title or "").strip())
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def is_aggregator(domain: str) -> bool:
    domain = (domain or "").lower()
    if domain.startswith("www."):
        domain = domain[4:]
    return any(domain == a or domain.endswith("." + a) for a in AGGREGATORS)


def detect_wire(*texts: str) -> str | None:
    for text in texts:
        for pattern, _ in WIRE_PATTERNS:
            hit = pattern.search(text or "")
            if hit:
                key = hit.group(1).lower()
                return WIRE_NAMES.get(key, "a wire service")
    return None


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _same_story(a: SearchResult, b: SearchResult) -> bool:
    """Conservative on purpose.

    Two outlets saying "kills 14" and "kills 18" have similar headlines and are
    not the same report — collapsing them would hide the disagreement this tool
    exists to show. So only an identical headline (modulo the publisher suffix)
    or near-identical body text counts as a copy. Similar wording alone does not.
    """
    if title_key(a.title) == title_key(b.title):
        return True
    return _copied_body(a, b)


def _copied_body(a: SearchResult, b: SearchResult) -> bool:
    left, right = tokens(a.description), tokens(b.description)
    if len(left) < 10 or len(right) < 10:
        return False
    return jaccard(left, right) >= 0.82


def deduplicate(results: list[SearchResult]) -> tuple[list[Row], dict]:
    """Group duplicates and syndicated copies, keeping one representative each."""
    groups: list[list[SearchResult]] = []
    seen_urls: dict[str, int] = {}
    duplicate_urls = 0

    for res in results:
        url = res.url.rstrip("/")
        if url in seen_urls:
            duplicate_urls += 1
            continue
        placed = False
        for group in groups:
            if _same_story(group[0], res):
                group.append(res)
                placed = True
                break
        if not placed:
            groups.append([res])
        seen_urls[url] = len(groups) - 1

    rows: list[Row] = []
    merged_copies = 0
    for group in groups:
        group.sort(key=_preference)
        primary = group[0]
        others = [r for r in group[1:]]
        merged_copies += len(others)
        wire = detect_wire(primary.title, primary.description,
                           *[r.title for r in others], *[r.description for r in others])
        row = Row(
            result=primary,
            wire=wire,
            also_reported_by=[{
                "publisher": r.publisher,
                "domain": r.domain,
                "url": r.url,
                "is_aggregator": is_aggregator(r.domain),
            } for r in others],
        )
        rows.append(row)

    stats = {
        "duplicate_urls_collapsed": duplicate_urls,
        "syndicated_copies_collapsed": merged_copies,
        "stories": len(rows),
    }
    return rows, stats


def _preference(result: SearchResult) -> tuple:
    """Pick the most useful host to display for a story.

    Prefer real publishers over aggregators, then the provider's own ordering.
    """
    return (is_aggregator(result.domain), result.provider_rank)


def score_relevance(row: Row, query: str, max_rank: int) -> float:
    """Overlap between the query and the result text, nudged by provider order.

    Deliberately simple and explainable: no hidden model, no invented confidence.
    """
    q = tokens(query)
    if not q:
        return 0.0
    res = row.result
    title_overlap = len(q & tokens(res.title)) / len(q)
    desc_overlap = len(q & tokens(res.description)) / len(q)
    publisher_overlap = len(q & tokens(res.publisher)) / len(q)
    text_score = (2.0 * title_overlap + 1.0 * desc_overlap + 0.5 * publisher_overlap) / 3.5
    prior = 0.15 * (1.0 - (res.provider_rank / max(1, max_rank)))
    return round(min(1.0, text_score * 0.85 + prior), 3)


def relevance_label(score: float) -> str:
    if score >= 0.55:
        return "high"
    if score >= 0.28:
        return "medium"
    return "low"


def filter_by_date(rows: list[Row], days: int | None, now: datetime | None = None) -> tuple[list[Row], int]:
    """Keep unknown dates, but mark them. Dropping them would silently hide
    results; keeping them unmarked would fake a date match."""
    if not days:
        return rows, 0
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    kept: list[Row] = []
    dropped = 0
    for row in rows:
        published = row.result.published
        if published is None:
            row.date_unknown = True
            kept.append(row)
        elif published >= cutoff:
            kept.append(row)
        else:
            dropped += 1
    return kept, dropped


def rank(rows: list[Row], query: str) -> list[Row]:
    """Relevance first, but an original publisher outranks an aggregator.

    Aggregators are not excluded — a story only they carry is still worth
    reading. They simply should not sit above the outlet that reported it.
    """
    max_rank = max((r.result.provider_rank for r in rows), default=0)
    for row in rows:
        row.relevance = score_relevance(row, query, max_rank)
    return sorted(rows, key=lambda r: (is_aggregator(r.domain), -r.relevance,
                                       r.result.provider_rank))


def diversify(rows: list[Row], per_domain: int = 2) -> list[Row]:
    """Interleave hosts so no single publisher fills the page.

    Relevance order is preserved within each publisher; the page as a whole is
    spread across them. Not a substitute for independence — just less misleading.
    """
    buckets: dict[str, list[Row]] = {}
    order: list[str] = []
    for row in rows:
        if row.domain not in buckets:
            buckets[row.domain] = []
            order.append(row.domain)
        buckets[row.domain].append(row)

    out: list[Row] = []
    while any(buckets[d] for d in order):
        for domain in order:
            bucket = buckets[domain]
            for _ in range(per_domain):
                if bucket:
                    out.append(bucket.pop(0))
    return out


def paginate(rows: list[Row], page: int, page_size: int) -> tuple[list[Row], bool]:
    page = max(1, page)
    start = (page - 1) * page_size
    window = rows[start:start + page_size]
    return window, len(rows) > start + page_size


def independent_count(row: Row) -> int:
    """Distinct non-aggregator hosts carrying this story."""
    domains = {row.result.domain} | {o["domain"] for o in row.also_reported_by}
    return len({d for d in domains if not is_aggregator(d)})
