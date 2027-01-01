"""FastAPI application."""
from __future__ import annotations

import os
import platform
import socket
import sys
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, storage
from .analyze import analyze
from .bias import source_profile_dims
from .extract import outlet_name
from .providers import get_provider
from .search import availability_summary
from .search import service as search_service

STARTED = time.time()


@asynccontextmanager
async def lifespan(app: FastAPI):
    storage.init()
    yield


app = FastAPI(title=config.APP_NAME, version=config.APP_VERSION, lifespan=lifespan)

# The frontend is deployed separately (GitHub Pages), so every browser request to
# this API is cross-origin. No cookies or credentials are used, so a permissive
# origin policy is safe here; set SYNTHESIS_CORS_ORIGINS to narrow it.
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
    max_age=86400,
)


class AnalyzeRequest(BaseModel):
    urls: list[str] = Field(default_factory=list)
    raw: str | None = None
    url: str | None = None
    # Optional provenance when the URLs came from a search session.
    query: str | None = None
    scope: str | None = None


def _collect_urls(req_model: AnalyzeRequest) -> list[str]:
    urls = list(req_model.urls)
    if req_model.url:
        urls.append(req_model.url)
    if req_model.raw:
        for chunk in req_model.raw.replace(",", "\n").split("\n"):
            if chunk.strip():
                urls.append(chunk.strip())
    return urls


@app.get("/api/health")
async def health():
    return {"ok": True, "instance": config.INSTANCE_ID, "uptime_seconds": round(time.time() - STARTED, 1)}


@app.get("/api/runtime")
async def runtime():
    """Diagnostics for comparing deployments of the same build."""
    return {
        "instance_id": config.INSTANCE_ID,
        "pid": os.getpid(),
        "hostname": socket.gethostname(),
        "port": config.PORT,
        "cwd": os.getcwd(),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "started_at": datetime.fromtimestamp(STARTED, timezone.utc).isoformat(timespec="seconds"),
        "uptime_seconds": round(time.time() - STARTED, 1),
        "db": storage.db_info(),
        "provider": {"name": get_provider().name, "available": get_provider().available},
        "env": {k: os.environ.get(k) for k in
                ("SYNTHESIS_DB", "SYNTHESIS_INSTANCE", "SYNTHESIS_PROVIDER", "PORT")},
    }


@app.get("/api/capabilities")
async def capabilities():
    provider = get_provider()
    return {
        "input_modes": ["url", "search"],
        "max_urls": 8,
        "provider": {"name": provider.name, "available": provider.available},
        "provider_configurable": True,
        "search": availability_summary(),
        "bias": {
            "measures": ["rhetorical intensity", "sourcing transparency",
                         "naming of the actor", "headline emphasis", "hedging density"],
            "does_not_measure": ["political direction", "factual accuracy"],
            "article_vs_source_levels": True,
            "comparative_framing": True,
        },
    }


@app.post("/api/analyze")
async def analyze_endpoint(req: AnalyzeRequest):
    urls = _collect_urls(req)
    if not urls:
        raise HTTPException(status_code=400, detail="Supply at least one URL.")
    try:
        result = await analyze(urls)
    except Exception as exc:  # never leak a traceback to the client
        return JSONResponse(status_code=500, content={
            "ok": False, "error": f"Analysis failed: {type(exc).__name__}.",
        })
    if req.query or req.scope:
        result["search_origin"] = {"query": req.query, "scope": req.scope}
    if result.get("ok"):
        try:
            result["analysis_id"] = storage.save_analysis(result)
        except Exception as exc:
            result["storage_warning"] = f"Result not persisted ({type(exc).__name__})."
    return result


@app.get("/api/analyses")
async def list_analyses(limit: int = 20):
    return {"analyses": storage.recent_analyses(max(1, min(limit, 100)))}


@app.get("/api/analyses/{analysis_id}")
async def get_analysis(analysis_id: str):
    row = storage.get_analysis(analysis_id)
    if not row:
        raise HTTPException(status_code=404, detail="Unknown analysis id.")
    return row


@app.get("/api/sources")
async def list_sources():
    out = []
    for row in storage.source_domains():
        out.append({**row, "name": outlet_name(row["domain"])})
    return {"sources": out}


@app.get("/api/sources/{domain}")
async def get_source(domain: str):
    rows = storage.source_metric_rows(domain)
    if not rows:
        raise HTTPException(status_code=404, detail="No observations stored for that outlet.")
    dims = source_profile_dims(rows)
    return {
        "domain": domain,
        "name": outlet_name(domain),
        "level": "source",
        "sample_size": len(rows),
        "dimensions": [
            {"key": d.key, "label": d.label, "value": d.value, "score": d.score,
             "confidence": d.confidence, "evidence": d.evidence, "note": d.note}
            for d in dims
        ],
        "stance": None,
        "stance_confidence": "unknown",
        "stance_basis": (
            "Aggregated from articles this tool has analysed. It describes measured "
            "rhetoric and sourcing only, never accuracy or political direction."),
    }


@app.get("/api/methodology")
async def methodology():
    return {
        "pipeline": [
            "Fetch each URL and extract the article body.",
            "Select checkable claims (declarative, attributed, quantified sentences).",
            "Align claims across outlets on event type, named subject and reported figures.",
            "Detect disagreement: differing figures, negation, opposite directions, dates.",
            "Assign epistemic status and a confidence ceiling per finding.",
            "Measure framing and sourcing per article; compare relatively across outlets.",
        ],
        "status_rules": {
            "established": "3+ independent outlets, no detected conflict",
            "corroborated": "2 outlets, no detected conflict",
            "contested": "outlets report the same event with conflicting detail",
            "single_source": "1 outlet only",
            "opinion": "interpretation rather than a reported fact",
        },
        "confidence_caps": {
            "established": 0.85, "corroborated": 0.75, "contested": 0.55,
            "single_source": 0.42, "opinion": 0.35,
        },
        "certainty_principle": (
            "Status determines wording. A single-source claim cannot be phrased as agreed, "
            "and confidence cannot exceed its status ceiling regardless of how many times "
            "a claim is repeated."
        ),
        "known_limits": [
            "Rule-based claim selection can miss or over-group details.",
            "No editorial-lean reference data: political direction is not inferred.",
            "Blocked publishers cannot be read; failures are reported, never guessed.",
            "Only the supplied URLs are compared.",
        ],
    }


@app.get("/api/search")
async def search_endpoint(
    q: str = "",
    scope: str = "web",
    days: int | None = None,
    page: int = 1,
    page_size: int = 20,
):
    """Discover candidate articles. Produces no analysis: selection feeds /api/analyze."""
    return await search_service.run_search(
        q, scope=scope, days=days, page=page, page_size=page_size,
    )


@app.get("/api/search/sources")
async def search_sources_endpoint():
    """What can be searched, with which providers, and what the curated list contains."""
    return search_service.sources_payload()


# Local development convenience: serve the same static site that GitHub Pages
# hosts, so `./run.sh` and the deployed site exercise identical frontend code.
# Registered last so every /api route above wins.
if config.STATIC_DIR.is_dir():
    app.mount("/", StaticFiles(directory=config.STATIC_DIR, html=True), name="static")
