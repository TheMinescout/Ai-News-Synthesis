"""Optional OpenAI-compatible provider.

Off unless configured. When configured it may propose a topic label and an
editorial-lean reading per source, but every reading must cite verbatim phrases
from the article, confidence is capped, and the result is labelled model-assessed
so it is never mistaken for a measured property of the text.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any

import httpx

from ..models import Claim, Finding, SourceDoc
from .base import PROVIDER_CONFIDENCE_CAP, STANCE_LABELS, ground_quote

SYSTEM = (
    "You assess the editorial framing of one news article. You must answer only from "
    "the article text supplied. Cite verbatim phrases as evidence; if the text does not "
    "support a leaning, answer 'unknown'. Political leaning is not a measure of accuracy. "
    "Reply with JSON only."
)

USER_TMPL = """Article outlet: {name}
Headline: {title}

Text:
\"\"\"
{text}
\"\"\"

Return JSON:
{{"topic": "short topic label (<=6 words)",
  "stance": {{"label": "one of {labels}",
              "confidence": 0.0-1.0,
              "evidence_phrases": ["verbatim phrase from the text", "..."],
              "reasoning": "one or two sentences"}}}}
"""


class OpenAICompatibleProvider:
    name = "openai-compatible"
    available = False

    def __init__(self) -> None:
        self.base_url = os.environ.get("LLM_BASE_URL", "").rstrip("/")
        self.api_key = os.environ.get("LLM_API_KEY", "")
        self.model = os.environ.get("LLM_MODEL", "")
        self.max_sources = int(os.environ.get("LLM_MAX_SOURCES", "4") or 4)
        self.available = bool(self.base_url and self.api_key and self.model)

    async def _one(self, client: httpx.AsyncClient, doc: SourceDoc) -> dict[str, Any] | None:
        prompt = USER_TMPL.format(name=doc.name, title=doc.title,
                                  text=doc.text[:6000], labels=", ".join(STANCE_LABELS))
        try:
            r = await client.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={"model": self.model, "temperature": 0.1,
                      "messages": [{"role": "system", "content": SYSTEM},
                                   {"role": "user", "content": prompt}]},
            )
            r.raise_for_status()
            content = r.json()["choices"][0]["message"]["content"]
        except Exception:
            return None
        return self._parse(content, doc)

    def _parse(self, content: str, doc: SourceDoc) -> dict[str, Any] | None:
        match = re.search(r"\{.*\}", content, re.S)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
        stance = data.get("stance") or {}
        label = str(stance.get("label", "unknown")).strip().lower()
        if label not in STANCE_LABELS:
            label = "unknown"
        phrases = [p for p in (stance.get("evidence_phrases") or []) if isinstance(p, str)]
        grounded = [p for p in phrases if ground_quote(p, doc.text)]
        # No verbatim evidence means no assessment: an unsupported leaning is dropped.
        if label != "unknown" and not grounded:
            label = "unknown"
        try:
            conf = float(stance.get("confidence", 0))
        except (TypeError, ValueError):
            conf = 0.0
        conf = max(0.0, min(PROVIDER_CONFIDENCE_CAP, conf))
        return {
            "stance": {
                "label": label,
                "confidence": round(conf, 2),
                "basis": "model-assessed",
                "evidence_phrases": grounded[:6],
                "dropped_phrases": [p for p in phrases if p not in grounded][:6],
                "reasoning": str(stance.get("reasoning", ""))[:500],
            },
            "topic": str(data.get("topic", ""))[:80],
            "source": doc.id,
        }

    async def enrich(self, docs: dict[str, SourceDoc], claims: list[Claim],
                     findings: list[Finding]) -> dict[str, Any] | None:
        if not self.available:
            return None
        async with httpx.AsyncClient(timeout=45.0) as client:
            results = []
            for doc in list(docs.values())[: self.max_sources]:
                out = await self._one(client, doc)
                if out:
                    results.append(out)
        if not results:
            return None
        topic = next((r["topic"] for r in results if r.get("topic")), "")
        return {
            "kind": "model-assessed",
            "provider": self.name,
            "topic": topic,
            "stances": {r["source"]: r["stance"] for r in results},
            "note": ("Model-assessed readings, capped at confidence "
                     f"{PROVIDER_CONFIDENCE_CAP} and shown only when grounded in verbatim "
                     "quoted text. Not a measurement."),
        }
