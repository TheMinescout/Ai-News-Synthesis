"""Provider selection. Deterministic is the default and needs no configuration."""
from __future__ import annotations

import os

from .base import NullProvider
from .openai_compat import OpenAICompatibleProvider

_cached = None


def get_provider():
    global _cached
    if _cached is not None:
        return _cached
    choice = os.environ.get("SYNTHESIS_PROVIDER", "deterministic").strip().lower()
    if choice in ("openai", "openai-compatible", "openai_compatible", "llm"):
        candidate = OpenAICompatibleProvider()
        _cached = candidate if candidate.available else NullProvider()
    else:
        _cached = NullProvider()
    return _cached


def reset_provider_cache() -> None:
    global _cached
    _cached = None
