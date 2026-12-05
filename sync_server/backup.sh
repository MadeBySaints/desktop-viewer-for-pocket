#!/usr/bin/env bash
# Dump the entire sync state to a JSON file.
#
#   ./backup.sh https://pocket-sync.example.com "$SYNC_TOKEN" [out.json]
#   SYNC_URL=... SYNC_TOKEN=... ./backup.sh
#
# `since=0` returns every record, so the dump is a complete, restorable
# snapshot. Restore by posting it back (the server merges, so anything newer
# already on the server survives):
#
#   curl -fsS -X POST -H "Authorization: Bearer $SYNC_TOKEN" \
#     -H "Content-Type: application/json" -d @pocket-sync-backup.json \
#     https://pocket-sync.example.com/v1/sync
#
# Cron example (daily at 03:15, keeping 14 files):
#   15 3 * * * SYNC_URL=... SYNC_TOKEN=... /path/to/backup.sh
set -euo pipefail

URL="${1:-${SYNC_URL:-}}"
TOKEN="${2:-${SYNC_TOKEN:-}}"
OUT="${3:-pocket-sync-$(date +%Y%m%d-%H%M%S).json}"

if [ -z "$URL" ] || [ -z "$TOKEN" ]; then
    echo "usage: SYNC_URL=https://host SYNC_TOKEN=... $0 [url] [token] [out.json]" >&2
    exit 2
fi

URL="${URL%/}"
umask 077   # the dump is the entire notes payload

curl -fsS -H "Authorization: Bearer $TOKEN" "$URL/v1/sync?since=0" > "$OUT"

# A truncated or error-page dump is worse than none: make sure it parses.
python_bin="${PYTHON:-python3}"
command -v "$python_bin" >/dev/null 2>&1 || python_bin=python
"$python_bin" - "$OUT" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    payload = json.load(handle)
records = payload.get("records") if isinstance(payload, dict) else None
if not isinstance(records, dict):
    raise SystemExit(f"{sys.argv[1]} is not a sync dump")
print(f"{sys.argv[1]}: rev {payload.get('rev')}, {len(records)} record(s)")
PY
