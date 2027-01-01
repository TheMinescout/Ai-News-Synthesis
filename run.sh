#!/usr/bin/env bash
# Start one instance of AI News Synthesis.
#   ./run.sh 12000 work-1
# Both instances share the same SQLite file (WAL mode) so their behaviour can be
# compared against identical data.
set -euo pipefail

PORT="${1:-12000}"
INSTANCE="${2:-work-1}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

export PORT
export SYNTHESIS_INSTANCE="$INSTANCE"
export SYNTHESIS_DB="${SYNTHESIS_DB:-$ROOT/data/synthesis.db}"

mkdir -p "$ROOT/data"
exec python3 -m uvicorn app.main:app \
  --host 0.0.0.0 --port "$PORT" \
  --proxy-headers --forwarded-allow-ips='*' \
  --no-access-log
