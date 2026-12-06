"""SQLite storage for everything the user adds to a recording.

Notes, tags, hidden flags and AI breakdowns used to live in one `data.json`
document that was rewritten on every keystroke-debounce. That works for a few
hundred recordings, but it makes every save a full-file write, blocks running
two windows (they would overwrite each other), and means search and history
have to be bolted on elsewhere.

This module keeps the same record shape `sync_client.py` defines, so the sync
protocol and the merge rules are unchanged, but stores one row per recording
in `library.sqlite3` next to the settings. `settings_store.load_data()` still
returns the familiar `{"version": 2, "records": {...}, "lastSyncRev": n}`
dictionary, because the viewer, the exporter and the tests all speak that
shape.

The file is derived from nothing: it is the only copy of a user's notes, so it
is opened with WAL and `synchronous=FULL`, and a corrupt file is moved aside
rather than silently replaced.
"""
import json
import os
import sqlite3
import threading
from datetime import datetime

DB_FILENAME = "library.sqlite3"


class RecordStore:
    """One SQLite file holding the per-recording records plus small metadata."""

    def __init__(self, path):
        self.path = path
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        self._lock = threading.Lock()
        self._db = None
        try:
            self._open()
        except sqlite3.DatabaseError:
            # This file is the only copy of the user's notes, so a corrupt one
            # must be kept, not replaced: move it aside and start empty so the
            # app opens and the user can be told where the old file is.
            self._discard_corrupt_file()
            self._open()

    def _discard_corrupt_file(self):
        try:
            if self._db is not None:
                self._db.close()
        except sqlite3.Error:
            pass
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        for suffix in ("", "-wal", "-shm"):
            try:
                os.replace(self.path + suffix, f"{self.path}{suffix}.corrupt-{stamp}")
            except OSError:
                pass

    # -- lifecycle --
    def _open(self):
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute("PRAGMA busy_timeout=5000")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS records ("
            " recording_id TEXT PRIMARY KEY,"
            " hidden INTEGER NOT NULL DEFAULT 0,"
            " hidden_at TEXT,"
            " note TEXT NOT NULL DEFAULT '',"
            " tags TEXT NOT NULL DEFAULT '[]',"
            " note_at TEXT,"
            " breakdown TEXT NOT NULL DEFAULT '',"
            " breakdown_at TEXT)"
        )
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        self._db.commit()

    def close(self):
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    # -- records --
    def is_empty(self):
        with self._lock:
            row = self._db.execute("SELECT COUNT(*) FROM records").fetchone()
        return int(row[0] or 0) == 0

    def load_all(self):
        """{recording id: record} in the sync_client record shape."""
        with self._lock:
            rows = self._db.execute(
                "SELECT recording_id, hidden, hidden_at, note, tags, note_at, breakdown, breakdown_at"
                " FROM records"
            ).fetchall()
        records = {}
        for rec_id, hidden, hidden_at, note, tags, note_at, breakdown, breakdown_at in rows:
            try:
                tag_list = json.loads(tags or "[]")
            except json.JSONDecodeError:
                tag_list = []
            records[rec_id] = {
                "hidden": bool(hidden),
                "hiddenAt": hidden_at or None,
                "note": note or "",
                "tags": [str(tag) for tag in tag_list] if isinstance(tag_list, list) else [],
                "noteAt": note_at or None,
                "breakdown": breakdown or "",
                "breakdownAt": breakdown_at or None,
            }
        return records

    def save_all(self, records):
        """Make the store match `records` exactly (upsert present, delete absent).

        The caller hands over the whole map, which is how the viewer already
        works: undo, restore and sync merges all produce a complete map.
        """
        rows = []
        for rec_id, record in (records or {}).items():
            if not isinstance(rec_id, str) or not rec_id or not isinstance(record, dict):
                continue
            rows.append(
                (
                    rec_id,
                    1 if record.get("hidden") else 0,
                    record.get("hiddenAt") or None,
                    record.get("note") if isinstance(record.get("note"), str) else "",
                    json.dumps([str(tag) for tag in (record.get("tags") or [])]),
                    record.get("noteAt") or None,
                    record.get("breakdown") if isinstance(record.get("breakdown"), str) else "",
                    record.get("breakdownAt") or None,
                )
            )
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                keep = {row[0] for row in rows}
                if keep:
                    placeholders = ",".join("?" for _ in keep)
                    self._db.execute(
                        f"DELETE FROM records WHERE recording_id NOT IN ({placeholders})",
                        tuple(keep),
                    )
                else:
                    self._db.execute("DELETE FROM records")
                self._db.executemany(
                    "INSERT INTO records (recording_id, hidden, hidden_at, note, tags, note_at,"
                    " breakdown, breakdown_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
                    " ON CONFLICT(recording_id) DO UPDATE SET"
                    " hidden = excluded.hidden, hidden_at = excluded.hidden_at,"
                    " note = excluded.note, tags = excluded.tags, note_at = excluded.note_at,"
                    " breakdown = excluded.breakdown, breakdown_at = excluded.breakdown_at",
                    rows,
                )
                self._db.commit()
            except Exception:
                self._db.rollback()
                raise

    # -- metadata (last sync revision) --
    def get_meta(self, key, default=None):
        with self._lock:
            row = self._db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key, value):
        with self._lock:
            self._db.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )
            self._db.commit()


def store_path(config_dir):
    return os.path.join(config_dir, DB_FILENAME)
