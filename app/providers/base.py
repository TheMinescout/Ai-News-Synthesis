"""Provider interface for optional model-assisted enrichment.

The certainty machinery in `synthesis` is deliberately provider-independent: a
provider may add context, never confidence. Anything a provider returns is
grounded against the source text before it is shown, and its confidence is capped.
"""
from __future__ import annotations

from typing import Any, Protocol

from ..models import Claim, Finding, SourceDoc

STANCE_LABELS = ("left", "center-left", "center", "center-right", "right", "unknown")
PROVIDER_CONFIDENCE_CAP = 0.60


class Provider(Protocol):
    name: str
    available: bool

    async def enrich(self, docs: dict[str, SourceDoc], claims: list[Claim],
                     findings: list[Finding]) -> dict[str, Any] | None: ...


class NullProvider:
    """Default. The deterministic engine is the product; this adds nothing."""

    name = "deterministic"
    available = False

    async def enrich(self, docs, claims, findings):
        return None


def ground_quote(phrase: str, text: str) -> bool:
    """A provider may only cite wording that actually appears in the article."""
    needle = " ".join(phrase.lower().split())
    hay = " ".join(text.lower().split())
    if not needle or len(needle) < 4:
        return False
    return needle in hay
