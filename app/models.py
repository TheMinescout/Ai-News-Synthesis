"""Internal data structures for the analysis engine."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any


@dataclass
class SourceDoc:
    id: str
    url: str
    domain: str
    name: str
    title: str
    text: str
    published: str | None = None
    author: str | None = None
    ok: bool = True
    error: str | None = None
    error_kind: str | None = None
    word_count: int = 0

    def public(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("text", None)
        return d


@dataclass
class Claim:
    id: str
    source_id: str
    text: str
    index: int
    score: float
    numbers: list[dict] = field(default_factory=list)
    attributed: bool = False
    hedged: bool = False
    opinion: bool = False
    has_agent: bool = False
    entities: list[str] = field(default_factory=list)
    content: set[str] = field(default_factory=set, repr=False)

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "source_id": self.source_id,
            "text": self.text,
            "attributed": self.attributed,
            "hedged": self.hedged,
            "opinion": self.opinion,
            "numbers": [{"raw": n["raw"], "value": n["value"]} for n in self.numbers],
        }


@dataclass
class Conflict:
    kind: str                       # numeric | negation | opposition | timing
    source_a: str
    source_b: str
    claim_a: str
    claim_b: str
    detail: str
    claim_a_id: str = ""
    claim_b_id: str = ""
    value_a: str | None = None
    value_b: str | None = None


@dataclass
class Cluster:
    id: str
    claims: list[Claim]
    source_ids: list[str]
    conflicts: list[Conflict] = field(default_factory=list)
    status: str = "single_source"
    confidence: float = 0.3
    confidence_label: str = "low"
    status_reason: str = ""
    summary: str = ""
    hedged_text: str = ""
    caveats: list[str] = field(default_factory=list)
    alignment_reasons: list[str] = field(default_factory=list)


@dataclass
class Finding:
    id: str
    status: str
    claim: str
    sources: list[str]
    source_names: list[str]
    confidence: float
    confidence_label: str
    status_reason: str
    quotes: list[dict] = field(default_factory=list)
    conflicts: list[Conflict] = field(default_factory=list)
    caveats: list[str] = field(default_factory=list)
    alignment_reasons: list[str] = field(default_factory=list)


@dataclass
class BiasDimension:
    key: str
    label: str
    value: str
    score: float | None
    confidence: str
    evidence: list[dict[str, Any]]
    note: str = ""


@dataclass
class BiasAssessment:
    level: str                       # "article" | "source"
    subject: str
    sample_size: int
    dimensions: list[BiasDimension] = field(default_factory=list)
    stance: str | None = None
    stance_confidence: str = "unknown"
    stance_basis: str = ""
    disclaimer: str = ""
