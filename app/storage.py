"""SQLite persistence.

Two instances of this app may run at once against the same file, so the database is
opened in WAL mode with a busy timeout. Analytics are written in short transactions
and reads never block a write for long.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .config import DB_PATH

_lock = threading.Lock()
_ready = False

SCHEMA = """
CREATE TABLE IF NOT EXISTS analyses (
    id          TEXT PRIMARY KEY,
    created_at  TEXT NOT NULL,
    topic       TEXT,
    n_sources   INTEGER,
    certainty   REAL,
    payload     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS article_metrics (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    domain       TEXT NOT NULL,
    url          TEXT NOT NULL,
    analyzed_at  TEXT NOT NULL,
    intensity    REAL,
    sourcing     REAL,
    agency       REAL,
    headline     REAL,
    hedging      REAL,
    word_count   INTEGER,
    published    TEXT
);

CREATE INDEX IF NOT EXISTS idx_metrics_domain ON article_metrics(domain);
CREATE INDEX IF NOT EXISTS idx_analyses_created ON analyses(created_at DESC);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=15000")
    return conn


def init() -> None:
    global _ready
    with _lock:
        conn = _connect()
        try:
            conn.executescript(SCHEMA)
            conn.commit()
        finally:
            conn.close()
        _ready = True


def ensure_ready() -> None:
    if not _ready:
        init()


def db_info() -> dict:
    return {
        "path": str(DB_PATH),
        "exists": Path(DB_PATH).exists(),
        "size_bytes": Path(DB_PATH).stat().st_size if Path(DB_PATH).exists() else 0,
        "journal_mode": _journal_mode(),
    }


def _journal_mode() -> str:
    try:
        conn = _connect()
        try:
            row = conn.execute("PRAGMA journal_mode").fetchone()
            return row[0] if row else "unknown"
        finally:
            conn.close()
    except sqlite3.Error:
        return "unavailable"


def save_analysis(payload: dict) -> str:
    """Persist one analysis plus the per-article framing metrics it measured."""
    ensure_ready()
    analysis_id = uuid.uuid4().hex[:12]
    created = _now()
    counts = payload.get("counts") or {}
    certainty = ((payload.get("narrative") or {}).get("certainty") or {}).get("score")
    with _lock:
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO analyses (id, created_at, topic, n_sources, certainty, payload) "
                "VALUES (?,?,?,?,?,?)",
                (analysis_id, created, payload.get("topic"),
                 counts.get("sources"), certainty, json.dumps(payload)),
            )
            rows = []
            for src in payload.get("sources") or []:
                dims = {d["key"]: d.get("score") for d in (src.get("bias") or {}).get("dimensions", [])}
                rows.append((src.get("domain"), src.get("url"), created,
                             dims.get("intensity"), dims.get("sourcing"), dims.get("agency"),
                             dims.get("headline"), dims.get("hedging"),
                             src.get("word_count"), src.get("published")))
            if rows:
                conn.executemany(
                    "INSERT INTO article_metrics (domain, url, analyzed_at, intensity, sourcing, "
                    "agency, headline, hedging, word_count, published) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
            conn.commit()
        finally:
            conn.close()
    return analysis_id


def get_analysis(analysis_id: str) -> dict | None:
    ensure_ready()
    with _lock:
        conn = _connect()
        try:
            row = conn.execute("SELECT id, created_at, payload FROM analyses WHERE id = ?",
                               (analysis_id,)).fetchone()
        finally:
            conn.close()
    if not row:
        return None
    return {"id": row["id"], "created_at": row["created_at"],
            "payload": json.loads(row["payload"])}


def recent_analyses(limit: int = 20) -> list[dict]:
    ensure_ready()
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT id, created_at, topic, n_sources, certainty FROM analyses "
                "ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        finally:
            conn.close()
    return [dict(r) for r in rows]


def source_metric_rows(domain: str) -> list[dict]:
    ensure_ready()
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT intensity, sourcing, agency, headline, hedging, analyzed_at, url "
                "FROM article_metrics WHERE domain = ? ORDER BY analyzed_at DESC", (domain,)
            ).fetchall()
        finally:
            conn.close()
    return [dict(r) for r in rows]


def source_domains() -> list[dict]:
    ensure_ready()
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT domain, COUNT(*) AS n, MIN(analyzed_at) AS first_seen, "
                "MAX(analyzed_at) AS last_seen FROM article_metrics GROUP BY domain "
                "ORDER BY n DESC").fetchall()
        finally:
            conn.close()
    return [dict(r) for r in rows]
