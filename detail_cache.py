"""On-disk cache of recording details.

Gives the app three things it did not have: summaries/transcripts that survive
a restart (so reading and exporting work offline), one API call per recording
instead of one per click per session, and full-text search across everything
Pocket captured rather than just titles and local notes.

One SQLite file next to the user's settings; every row is the raw detail
payload, so the Summary/Transcript/Mind Map/Raw JSON tabs all stay derivable.
"""
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone

import content
import settings_store


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _escape_like(value):
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class DetailCache:
    def __init__(self, path=None):
        self.path = path or os.path.join(settings_store.config_dir(), "cache.sqlite3")
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        self._lock = threading.Lock()
        self._db = None
        try:
            self._open()
        except sqlite3.DatabaseError:
            # This file is derived data, so a corrupt one must never stop the app
            # from starting: move it aside and rebuild.
            self._discard_corrupt_file()
            self._open()

    def _open(self):
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA busy_timeout=5000")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS details ("
            " recording_id TEXT PRIMARY KEY,"
            " title TEXT NOT NULL DEFAULT '',"
            " fetched_at TEXT NOT NULL,"
            " payload TEXT NOT NULL,"
            " search_text TEXT NOT NULL)"
        )
        self._db.commit()

    def _discard_corrupt_file(self):
        try:
            if self._db is not None:
                self._db.close()
        except sqlite3.Error:
            pass
        for suffix in ("", "-wal", "-shm"):
            try:
                os.replace(self.path + suffix, self.path + suffix + ".corrupt")
            except OSError:
                pass

    def save(self, recording_id, detail, title=""):
        if not recording_id or not isinstance(detail, dict) or not detail:
            return
        payload = json.dumps(detail)
        text = content.search_text(detail, title)
        with self._lock:
            self._db.execute(
                "INSERT INTO details (recording_id, title, fetched_at, payload, search_text)"
                " VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT(recording_id) DO UPDATE SET"
                " title = excluded.title, fetched_at = excluded.fetched_at,"
                " payload = excluded.payload, search_text = excluded.search_text",
                (recording_id, title or "", _now(), payload, text),
            )
            self._db.commit()

    def load(self, recording_id):
        if not recording_id:
            return None
        with self._lock:
            row = self._db.execute(
                "SELECT payload FROM details WHERE recording_id = ?", (recording_id,)
            ).fetchone()
        if not row:
            return None
        try:
            payload = json.loads(row[0])
        except json.JSONDecodeError:
            return None
        return payload if isinstance(payload, dict) else None

    def search(self, needle):
        """Recording ids whose cached summary/transcript/mind map contains `needle`."""
        needle = (needle or "").strip().lower()
        if len(needle) < 2:
            return set()
        with self._lock:
            rows = self._db.execute(
                "SELECT recording_id FROM details WHERE search_text LIKE ? ESCAPE '\\'",
                (f"%{_escape_like(needle)}%",),
            ).fetchall()
        return {row[0] for row in rows}

    def ids(self):
        with self._lock:
            return {row[0] for row in self._db.execute("SELECT recording_id FROM details").fetchall()}

    def prune(self, keep_ids):
        """Drop cached details for recordings that no longer exist in Pocket."""
        stale = self.ids() - {str(i) for i in (keep_ids or ())}
        if not stale:
            return 0
        with self._lock:
            self._db.executemany("DELETE FROM details WHERE recording_id = ?", [(i,) for i in stale])
            self._db.commit()
        return len(stale)

    def clear(self):
        with self._lock:
            removed = int(self._db.execute("SELECT COUNT(*) FROM details").fetchone()[0])
            self._db.execute("DELETE FROM details")
            self._db.commit()
            return removed

    def close(self):
        with self._lock:
            self._db.close()
