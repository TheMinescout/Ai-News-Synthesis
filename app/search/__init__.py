"""Search provider registry.

Selection is explicit and inspectable: `resolve_provider()` always returns a
provider object, and that object can always explain whether it is usable and why.
Nothing here fabricates results when a provider is missing.
"""
from __future__ import annotations

import os

from .base import SearchError, SearchProvider, SearchResult
from .bing import BingNewsProvider
from .null import NullProvider
from .tavily import TavilyProvider

DEFAULT_PROVIDER = "auto"

_REGISTRY = {
    "bing_news": BingNewsProvider,
    "tavily": TavilyProvider,
}

ALIASES = {
    "bing": "bing_news",
    "bing_news_rss": "bing_news",
    "news": "bing_news",
    "off": "disabled",
    "none": "disabled",
    "null": "disabled",
}


def resolve_provider(name: str | None = None) -> SearchProvider:
    """Pick a provider.

    auto (default): use Tavily when its key is configured, otherwise the keyless
    news index. An explicit name is honoured even when unusable, so the failure
    message can name the thing that is misconfigured.
    """
    choice = (name or os.environ.get("SYNTHESIS_SEARCH_PROVIDER", DEFAULT_PROVIDER)).strip().lower()
    choice = ALIASES.get(choice, choice)

    if choice == "disabled":
        return NullProvider()
    if choice in ("", "auto"):
        return TavilyProvider() if os.environ.get("TAVILY_API_KEY", "").strip() else BingNewsProvider()
    if choice in _REGISTRY:
        return _REGISTRY[choice]()
    return NullProvider(f"Unknown search provider '{choice}'. "
                        f"Known providers: {', '.join(sorted(_REGISTRY))}, disabled.")


def catalog() -> list[dict]:
    """Every provider and whether it could be used right now."""
    rows = []
    for name, cls in sorted(_REGISTRY.items()):
        rows.append(cls().describe())
    return rows


def availability_summary() -> dict:
    active = resolve_provider()
    usable, reason = active.availability()
    return {
        "available": usable,
        "reason": reason,
        "active": active.describe(),
        "catalog": catalog(),
    }


__all__ = [
    "SearchError", "SearchProvider", "SearchResult",
    "resolve_provider", "catalog", "availability_summary",
]
