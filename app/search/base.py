"""Search provider contracts.

Everything the rest of the app knows about a search backend is defined here:
what a result looks like, what can go wrong, and what a provider must declare
about itself before it is allowed to answer a query.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx


@dataclass
class SearchResult:
    """One discovered article, normalised across providers."""

    title: str
    url: str
    domain: str
    publisher: str
    published: datetime | None
    description: str
    provider_rank: int = 0
    provider: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


class SearchError(Exception):
    """A provider failure, classified so the UI can say something true.

    kinds:
      not_configured  no credentials or provider disabled
      auth            provider rejected the credentials
      rate_limit      provider refused because of quota
      timeout         provider did not answer in time
      network         provider unreachable
      provider_error  provider answered with something unusable
    """

    def __init__(self, kind: str, message: str, status_code: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.status_code = status_code

    def to_payload(self) -> dict[str, Any]:
        return {"kind": self.kind, "message": self.message, "status_code": self.status_code}


class SearchProvider(ABC):
    """A source of candidate articles.

    Providers only discover. They never extract, compare or score credibility —
    that stays in the synthesis engine, so adding a search backend cannot change
    what the product claims.
    """

    name: str = "unnamed"
    label: str = "Unnamed provider"
    requires_key: bool = False
    docs_url: str = ""
    scope_hint: str = ""

    @abstractmethod
    def availability(self) -> tuple[bool, str]:
        """(usable, reason). An unusable provider must say why, in words a person
        can act on. Search is never silently degraded."""

    @abstractmethod
    async def search(
        self,
        query: str,
        *,
        limit: int = 20,
        days: int | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> list[SearchResult]:
        """Return up to `limit` candidates. Raises SearchError on failure."""

    def describe(self) -> dict[str, Any]:
        usable, reason = self.availability()
        return {
            "name": self.name,
            "label": self.label,
            "available": usable,
            "reason": reason,
            "requires_key": self.requires_key,
            "docs_url": self.docs_url,
            "scope_hint": self.scope_hint,
        }


def default_timeout() -> httpx.Timeout:
    return httpx.Timeout(15.0, connect=8.0)
