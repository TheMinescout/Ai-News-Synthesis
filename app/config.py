"""Runtime configuration. Everything is env-overridable so the same image can run
as either deployment instance."""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
# The frontend is a plain static site kept in docs/ so GitHub Pages can serve the
# same files this backend does. One copy, two hosts.
STATIC_DIR = Path(os.environ.get("SYNTHESIS_STATIC_DIR", BASE_DIR.parent / "docs"))

DB_PATH = Path(os.environ.get("SYNTHESIS_DB", BASE_DIR.parent / "data" / "synthesis.db"))
INSTANCE_ID = os.environ.get("SYNTHESIS_INSTANCE", "local")
PORT = int(os.environ.get("PORT", "12000"))

# Browser origins allowed to call this API. The static site normally lives on a
# different host (GitHub Pages), so cross-origin requests are the expected case.
CORS_ORIGINS = [o.strip() for o in os.environ.get(
    "SYNTHESIS_CORS_ORIGINS", "*").split(",") if o.strip()]

APP_NAME = "AI News Synthesis"
APP_VERSION = "1.0.0"
