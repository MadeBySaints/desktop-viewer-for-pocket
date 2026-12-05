"""Self-hosted sync server for Desktop Viewer for Pocket.

A single-user sync endpoint for the app's notes, tags, AI breakdowns and
hidden-recording flags. Stdlib only (no pip install), one SQLite file,
bearer-token auth:

    GET  /healthz                                  -> {"ok": true}   (unauthenticated)
    GET  /v1/sync?since=<rev>                      -> {"rev": n, "records": {...}}
    POST /v1/sync                                  -> {"rev": n, "records": {...}}
    GET  /v1/history?recording_id=<id>&limit=<n>    -> {"versions": [...]}  newest first
    GET  /v1/devices                               -> {"devices": [{label, lastSeen}]}

Merging uses the exact rules the client uses (sync_client.merge_record), so
field-level last-write-wins behaves identically on both sides and a device
that changed only one field can't clobber another field changed elsewhere.

Every change keeps the previous version, because last-write-wins plus a client
clock that is wrong can otherwise destroy a long note with no way back.

Configuration is environment-only:

    SYNC_TOKEN   required unless SYNC_TOKENS is set; one shared token
    SYNC_TOKENS  optional "label:token,label:token" for one token per device,
                 so a single lost laptop can be revoked without re-keying all
    SYNC_DB      SQLite path (default /data/sync.sqlite3)
    SYNC_HOST    bind address (default 0.0.0.0, behind a tunnel/proxy)
    SYNC_PORT    default 8080

Run locally:  SYNC_TOKEN=dev-token-please-change SYNC_DB=/tmp/sync.sqlite3 python sync_server/sync_server.py
"""
import hmac
import json
import os
import sqlite3
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

try:
    from sync_client import merge_record, now_ts
except ImportError:  # running from the repo root rather than the image layout
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from sync_client import merge_record, now_ts

MAX_BODY_BYTES = 2 * 1024 * 1024
MIN_TOKEN_LENGTH = 16
HISTORY_KEEP = 10
DEVICE_TOUCH_SECONDS = 60


def parse_tokens(environ):
    """{token: label} from SYNC_TOKEN and/or SYNC_TOKENS. Short tokens are refused."""
    tokens = {}
    single = (environ.get("SYNC_TOKEN") or "").strip()
    if single:
        tokens[single] = "default"
    for entry in (environ.get("SYNC_TOKENS") or "").split(","):
        entry = entry.strip()
        if not entry:
            continue
        label, _, value = entry.partition(":")
        if not value:
            label, value = "device", label
        label, value = label.strip() or "device", value.strip()
        if value:
            tokens[value] = label
    return {token: label for token, label in tokens.items() if len(token) >= MIN_TOKEN_LENGTH}


class Store:
    """All sync state in one SQLite file: a single-row state document, a history
    table for undo, and a devices table for last-seen tracking.

    A single state row is deliberate -- this is a personal notes payload
    measured in kilobytes, so atomic whole-document writes are simpler and
    safer than per-row SQL upserts. WAL keeps a crash from tearing the commit.
    """

    def __init__(self, path):
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        self._lock = threading.Lock()
        self._last_touch = {}
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute("PRAGMA busy_timeout=5000")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS state ("
            " id INTEGER PRIMARY KEY CHECK (id = 1),"
            " rev INTEGER NOT NULL,"
            " records TEXT NOT NULL)"
        )
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS history ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " recording_id TEXT NOT NULL,"
            " rev INTEGER NOT NULL,"
            " stored_at TEXT NOT NULL,"
            " record TEXT NOT NULL)"
        )
        self._db.execute(
            "CREATE INDEX IF NOT EXISTS history_by_recording ON history (recording_id, id)"
        )
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS devices ("
            " label TEXT PRIMARY KEY,"
            " last_seen TEXT NOT NULL)"
        )
        self._db.execute("INSERT OR IGNORE INTO state (id, rev, records) VALUES (1, 0, '{}')")
        self._db.commit()

    # -- state --
    def _read(self):
        rev, raw = self._db.execute("SELECT rev, records FROM state WHERE id = 1").fetchone()
        return int(rev), json.loads(raw)

    def pull(self, since):
        with self._lock:
            rev, entries = self._read()
            if since <= 0:
                return rev, {rec_id: entry["record"] for rec_id, entry in entries.items()}
            changed = {
                rec_id: entry["record"]
                for rec_id, entry in entries.items()
                if int(entry.get("rev") or 0) > since
            }
            return rev, changed

    def push(self, incoming):
        with self._lock:
            rev, entries = self._read()
            merged_out = {}
            changed = False
            for rec_id, record in incoming.items():
                if not isinstance(rec_id, str) or not rec_id or not isinstance(record, dict):
                    continue
                entry = entries.get(rec_id)
                if entry is None:
                    rev += 1
                    entries[rec_id] = {"rev": rev, "record": record}
                    merged_out[rec_id] = record
                    changed = True
                    continue
                previous = entry["record"]
                merged = merge_record(previous, record)
                if merged != previous:
                    rev += 1
                    self._remember(rec_id, rev, previous)
                    entries[rec_id] = {"rev": rev, "record": merged}
                    merged_out[rec_id] = merged
                    changed = True
                else:
                    merged_out[rec_id] = previous
            if changed:
                self._db.execute(
                    "UPDATE state SET rev = ?, records = ? WHERE id = 1",
                    (rev, json.dumps(entries)),
                )
                self._db.commit()
            return rev, merged_out

    def _remember(self, recording_id, rev, record):
        """Keep the previous version so a bad overwrite can be undone."""
        self._db.execute(
            "INSERT INTO history (recording_id, rev, stored_at, record) VALUES (?, ?, ?, ?)",
            (recording_id, rev, now_ts(), json.dumps(record)),
        )
        self._db.execute(
            "DELETE FROM history WHERE recording_id = ? AND id NOT IN ("
            " SELECT id FROM history WHERE recording_id = ? ORDER BY id DESC LIMIT ?)",
            (recording_id, recording_id, HISTORY_KEEP),
        )

    def history(self, recording_id, limit=HISTORY_KEEP):
        with self._lock:
            rows = self._db.execute(
                "SELECT rev, stored_at, record FROM history"
                " WHERE recording_id = ? ORDER BY id DESC LIMIT ?",
                (recording_id, max(1, int(limit))),
            ).fetchall()
        versions = []
        for rev, stored_at, raw in rows:
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                continue
            versions.append({"rev": int(rev), "storedAt": stored_at, "record": record})
        return versions

    # -- devices --
    def touch(self, label):
        """Record when a token was last used, at most once a minute."""
        now = time.time()
        with self._lock:
            if now - self._last_touch.get(label, 0) < DEVICE_TOUCH_SECONDS:
                return
            self._last_touch[label] = now
            self._db.execute(
                "INSERT INTO devices (label, last_seen) VALUES (?, ?)"
                " ON CONFLICT(label) DO UPDATE SET last_seen = excluded.last_seen",
                (label, now_ts()),
            )
            self._db.commit()

    def devices(self):
        with self._lock:
            rows = self._db.execute(
                "SELECT label, last_seen FROM devices ORDER BY last_seen DESC"
            ).fetchall()
        return [{"label": label, "lastSeen": last_seen} for label, last_seen in rows]


class Handler(BaseHTTPRequestHandler):
    server_version = "PocketSync/1.1"
    store = None
    tokens = {}

    # -- routing --
    def do_GET(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)

        if parsed.path == "/healthz":
            return self._json(200, {"ok": True})

        if parsed.path not in ("/v1/sync", "/v1/history", "/v1/devices"):
            return self._json(404, {"error": "not found"})
        label = self._authorized()
        if label is None:
            return self._json(401, {"error": "unauthorized"})
        self.store.touch(label)

        if parsed.path == "/v1/devices":
            return self._json(200, {"devices": self.store.devices()})

        if parsed.path == "/v1/history":
            recording_id = (query.get("recording_id") or [""])[0]
            if not recording_id:
                return self._json(400, {"error": "recording_id is required"})
            try:
                limit = int((query.get("limit") or [HISTORY_KEEP])[0])
            except ValueError:
                return self._json(400, {"error": "limit must be an integer"})
            versions = self.store.history(recording_id, limit)
            return self._json(200, {"recordingId": recording_id, "versions": versions})

        try:
            since = int((query.get("since") or ["0"])[0])
        except ValueError:
            return self._json(400, {"error": "since must be an integer"})
        rev, records = self.store.pull(since)
        return self._json(200, {"rev": rev, "records": records})

    def do_POST(self):
        if urlparse(self.path).path != "/v1/sync":
            return self._json(404, {"error": "not found"})
        label = self._authorized()
        if label is None:
            return self._json(401, {"error": "unauthorized"})
        self.store.touch(label)
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return self._json(400, {"error": "missing body"})
        if length > MAX_BODY_BYTES:
            # Drain a bounded amount before answering, otherwise the client is
            # still writing when we close and sees a broken pipe instead of 413.
            self._discard_body(length)
            return self._json(413, {"error": "payload too large"}, close=True)
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return self._json(400, {"error": "invalid JSON"})
        records = payload.get("records") if isinstance(payload, dict) else None
        if not isinstance(records, dict):
            return self._json(400, {"error": 'expected {"records": {...}}'})
        rev, merged = self.store.push(records)
        return self._json(200, {"rev": rev, "records": merged})

    # -- helpers --
    def _discard_body(self, length):
        remaining = min(length, MAX_BODY_BYTES * 4)
        while remaining > 0:
            chunk = self.rfile.read(min(remaining, 65536))
            if not chunk:
                break
            remaining -= len(chunk)

    def _authorized(self):
        """Return the token's label, or None. Compares in constant time."""
        header = self.headers.get("Authorization") or ""
        if not header.lower().startswith("bearer "):
            return None
        presented = header[7:].strip()
        for token, label in self.tokens.items():
            if hmac.compare_digest(presented.encode(), token.encode()):
                return label
        return None

    def _json(self, status, payload, close=False):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if close:
            self.close_connection = True
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        # Status line only -- never log records or tokens.
        sys.stdout.write(f"{self.address_string()} - {fmt % args}\n")
        sys.stdout.flush()


def main():
    tokens = parse_tokens(os.environ)
    if not tokens:
        sys.stderr.write(
            f"No usable sync token. Set SYNC_TOKEN (or SYNC_TOKENS="
            f"\"laptop:...,desktop:...\") with values of at least {MIN_TOKEN_LENGTH} characters, e.g.\n"
            "  SYNC_TOKEN=$(openssl rand -hex 32)\n"
        )
        return 2
    try:
        port = int(os.environ.get("SYNC_PORT") or 8080)
    except ValueError:
        sys.stderr.write("SYNC_PORT must be an integer\n")
        return 2

    Handler.store = Store(os.environ.get("SYNC_DB") or "/data/sync.sqlite3")
    Handler.tokens = tokens
    server = ThreadingHTTPServer((os.environ.get("SYNC_HOST") or "0.0.0.0", port), Handler)
    sys.stdout.write(
        f"pocket sync listening on {server.server_address[0]}:{port} "
        f"({len(tokens)} token(s): {', '.join(sorted(tokens.values()))})\n"
    )
    sys.stdout.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
