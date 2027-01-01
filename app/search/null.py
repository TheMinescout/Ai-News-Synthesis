"""A provider that refuses to search, on purpose.

Used when search is disabled or nothing is configured. It exists so the API can
report "search is unavailable" as a normal, explainable state instead of crashing
or returning an empty result list that looks like "no articles exist".
"""
from __future__ import annotations

import httpx

from .base import SearchError, SearchProvider, SearchResult


class NullProvider(SearchProvider):
    name = "disabled"
    label = "Search disabled"
    requires_key = False
    scope_hint = ""

    def __init__(self, reason: str | None = None):
        self.reason = reason or ("No search provider is configured on this backend. "
                                 "Set SYNTHESIS_SEARCH_PROVIDER and, if required, its API key. "
                                 "URL analysis works without search.")

    def availability(self) -> tuple[bool, str]:
        return False, self.reason

    async def search(
        self,
        query: str,
        *,
        limit: int = 20,
        days: int | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> list[SearchResult]:
        raise SearchError("not_configured", self.reason)
