"""Tavily provider.

Tavily is the supported keyed provider: it searches the wider web rather than a
news index, which is the point of the "Wider Web" scope. It is only used when
TAVILY_API_KEY is set; without a key it declares itself unavailable rather than
pretending to search.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

import httpx

from ..extract import domain_of, outlet_name
from .base import SearchError, SearchProvider, SearchResult, default_timeout

ENDPOINT = "https://api.tavily.com/search"


class TavilyProvider(SearchProvider):
    name = "tavily"
    label = "Tavily"
    requires_key = True
    docs_url = "https://docs.tavily.com/documentation/api-reference/endpoint/search"
    scope_hint = "Wider web, including primary sources and independent reporting."

    def __init__(self, api_key: str | None = None):
        self.api_key = (api_key if api_key is not None else os.environ.get("TAVILY_API_KEY", "")).strip()

    def availability(self) -> tuple[bool, str]:
        if not self.api_key:
            return False, ("TAVILY_API_KEY is not set on the backend. Set it to enable "
                           "wider-web search, or use the keyless news index.")
        return True, "Configured with TAVILY_API_KEY."

    async def search(
        self,
        query: str,
        *,
        limit: int = 20,
        days: int | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> list[SearchResult]:
        usable, reason = self.availability()
        if not usable:
            raise SearchError("not_configured", reason)
        query = (query or "").strip()
        if not query:
            raise SearchError("provider_error", "An empty query cannot be searched.")

        body: dict[str, object] = {
            "query": query,
            "max_results": max(1, min(limit, 50)),
            "topic": "news",
            "search_depth": os.environ.get("TAVILY_SEARCH_DEPTH", "basic"),
        }
        if days:
            body["days"] = int(days)

        own = client is None
        client = client or httpx.AsyncClient(timeout=default_timeout(), follow_redirects=True)
        try:
            try:
                res = await client.post(
                    ENDPOINT,
                    json=body,
                    headers={"Authorization": f"Bearer {self.api_key}",
                             "Content-Type": "application/json"},
                )
            except httpx.TimeoutException:
                raise SearchError("timeout", "Tavily did not respond in time.")
            except httpx.HTTPError as exc:
                raise SearchError("network", f"Could not reach Tavily ({type(exc).__name__}).")

            if res.status_code in (401, 403):
                raise SearchError("auth", "Tavily rejected the configured API key.", res.status_code)
            if res.status_code == 429:
                raise SearchError("rate_limit", "Tavily quota or rate limit reached. Try again later.", 429)
            if res.status_code >= 400:
                raise SearchError("provider_error", f"Tavily returned HTTP {res.status_code}.", res.status_code)

            try:
                data = res.json()
            except ValueError:
                raise SearchError("provider_error", "Tavily returned a response that is not JSON.")
            return self.parse(data)
        finally:
            if own:
                await client.aclose()

    def parse(self, data: dict) -> list[SearchResult]:
        rows = data.get("results")
        if not isinstance(rows, list):
            raise SearchError("provider_error", "Tavily returned no result list.")

        out: list[SearchResult] = []
        for rank, row in enumerate(rows):
            url = str(row.get("url") or "").strip()
            if not url.startswith(("http://", "https://")):
                continue
            domain = domain_of(url)
            out.append(SearchResult(
                title=str(row.get("title") or "").strip(),
                url=url,
                domain=domain,
                publisher=outlet_name(domain),
                published=_date(row.get("published_date")),
                description=str(row.get("content") or "").strip(),
                provider_rank=rank,
                provider=self.name,
                raw={"score": row.get("score")},
            ))
        return out


def _date(value: object) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%a, %d %b %Y %H:%M:%S %Z", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(text, fmt)
            return parsed.replace(tzinfo=parsed.tzinfo or timezone.utc).astimezone(timezone.utc)
        except ValueError:
            continue
    return None
