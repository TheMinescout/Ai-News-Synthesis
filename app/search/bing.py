"""Bing News RSS provider.

Chosen as the keyless default after testing alternatives (docs/SEARCH.md): the
feed exposes the publisher's own article URL inside the redirect link, plus a
real publication date. Google News RSS returns a JavaScript interstitial instead
of the publisher URL, and GDELT throttles to one request per five seconds from a
shared address, so neither can feed article extraction without guessing.
"""
from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qs, quote_plus, urlparse

import httpx

from ..extract import UA, domain_of, outlet_name
from .base import SearchError, SearchProvider, SearchResult, default_timeout

FEED = "https://www.bing.com/news/search?q={q}&format=RSS&count={n}"


class BingNewsProvider(SearchProvider):
    name = "bing_news"
    label = "Bing News RSS"
    requires_key = False
    docs_url = "https://www.bing.com/news/search"
    scope_hint = "News index; returns publisher URLs and publication dates."

    def availability(self) -> tuple[bool, str]:
        return True, "Keyless public feed; no credentials required."

    async def search(
        self,
        query: str,
        *,
        limit: int = 20,
        days: int | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> list[SearchResult]:
        query = (query or "").strip()
        if not query:
            raise SearchError("provider_error", "An empty query cannot be searched.")

        url = FEED.format(q=quote_plus(query), n=max(1, min(limit, 100)))
        own = client is None
        client = client or httpx.AsyncClient(timeout=default_timeout(), follow_redirects=True)
        try:
            try:
                res = await client.get(url, headers={"User-Agent": UA,
                                                    "Accept": "application/rss+xml,application/xml"})
            except httpx.TimeoutException:
                raise SearchError("timeout", "The news index did not respond in time.")
            except httpx.HTTPError as exc:
                raise SearchError("network", f"Could not reach the news index ({type(exc).__name__}).")

            if res.status_code in (401, 403):
                raise SearchError("auth", "The news index refused this server.", res.status_code)
            if res.status_code == 429:
                raise SearchError("rate_limit", "The news index is rate limiting this server. Try again shortly.", 429)
            if res.status_code >= 400:
                raise SearchError("provider_error", f"The news index returned HTTP {res.status_code}.", res.status_code)

            return self.parse(res.text, days=days)
        finally:
            if own:
                await client.aclose()

    def parse(self, payload: str, *, days: int | None = None) -> list[SearchResult]:
        if not (payload or "").strip():
            raise SearchError("provider_error", "The news index returned an empty response.")
        try:
            root = ET.fromstring(payload)
        except ET.ParseError:
            raise SearchError("provider_error", "The news index returned a response that is not valid RSS.")

        out: list[SearchResult] = []
        for rank, item in enumerate(root.findall(".//item")):
            url = _original_url((item.findtext("link") or "").strip())
            if not url:
                continue
            published = _parse_date(item.findtext("pubDate"))
            if days and published and (datetime.now(timezone.utc) - published).days > days:
                continue
            domain = domain_of(url)
            out.append(SearchResult(
                title=_text(item.findtext("title")),
                url=url,
                domain=domain,
                publisher=outlet_name(domain),
                published=published,
                description=_text(item.findtext("description")),
                provider_rank=rank,
                provider=self.name,
            ))
        return out


def _original_url(link: str) -> str:
    """Bing wraps results in an apiclick redirect; the publisher URL is in `url`."""
    if not link:
        return ""
    params = parse_qs(urlparse(link).query)
    candidate = (params.get("url") or [""])[0]
    if candidate.startswith(("http://", "https://")):
        return candidate
    if link.startswith(("http://", "https://")) and "bing.com" not in urlparse(link).netloc:
        return link
    return ""


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _text(value: str | None) -> str:
    cleaned = re.sub(r"<[^>]+>", " ", html.unescape(value or ""))
    return re.sub(r"\s+", " ", cleaned).strip()
