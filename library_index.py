"""Full-text index over everything Pocket captured, kept in SQLite FTS5.

The viewer's old search matched a title, a note, or one lowercased blob per
recording with `LIKE '%needle%'`: no ranking, no snippets, and no way to ask a
question that spans two recordings. This module chunks each recording's
transcript, summary, mind map and the user's own note into passages, and keeps
them in an FTS5 table so both the search box and "Ask Your Library" can rank
passages and quote the one that matched.

The index is derived data: it can always be rebuilt from the detail cache and
the record store, so a corrupt file is thrown away rather than repaired. It
lives in its own `index.sqlite3`, separate from `library.sqlite3`, so clearing
it can never touch a note.
"""
import hashlib
import json
import os
import re
import sqlite3
import threading
from datetime import datetime, timezone

CHUNK_CHARS = 1200
OVERLAP_CHARS = 150

_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_WORD = re.compile(r"[0-9a-z]{2,}")

# Words that would match almost every passage; dropping them keeps `OR`-joined
# natural-language queries meaningful.
_STOPWORDS = frozenset(
    """a about after all also am an and any are as at be been before being but by can
    could did do does doing for from had has have having he her here him his how i if in
    into is it its just me more most my no not of on or our out over own said same she
    should so some such than that the their them then there these they this those to too
    up us very was we were what when where which while who whom why will with would you
    your""".split()
)


def split_chunks(text, limit=CHUNK_CHARS, overlap=OVERLAP_CHARS):
    """Split prose into passages of at most `limit` characters.

    Sentences are the unit, so a passage never starts mid-sentence; `overlap`
    characters of the previous passage are carried over so a fact that sits on
    a boundary is still retrievable from either side.
    """
    limit = max(200, int(limit or CHUNK_CHARS))
    overlap = max(0, min(int(overlap or 0), limit // 2))
    sentences = []
    for block in re.split(r"\n\s*\n", text or ""):
        block = " ".join(block.split())
        if not block:
            continue
        for sentence in _SENTENCE.split(block):
            while len(sentence) > limit:
                # A wall of text with no punctuation still has to be chunked.
                sentences.append(sentence[:limit])
                sentence = sentence[limit:]
            if sentence:
                sentences.append(sentence)

    chunks = []
    current = ""
    for sentence in sentences:
        candidate = f"{current} {sentence}".strip() if current else sentence
        if len(candidate) <= limit or not current:
            current = candidate
            continue
        chunks.append(current)
        tail = current[-overlap:] if overlap else ""
        if tail:
            # Start the overlap at a word boundary rather than mid-word.
            space = tail.find(" ")
            tail = tail[space + 1 :] if space != -1 else ""
        current = f"{tail} {sentence}".strip() if tail else sentence
    if current:
        chunks.append(current)
    return chunks


def fingerprint(detail, title="", recorded_at="", note=""):
    """What makes a recording's index entry current.

    Startup indexing used to re-chunk every cached recording on every launch.
    Hashing the inputs it chunks from lets an unchanged recording be skipped in
    one comparison instead.
    """
    digest = hashlib.sha256()
    for part in (
        title or "",
        recorded_at or "",
        note or "",
        json.dumps(detail or {}, sort_keys=True, default=str),
    ):
        digest.update(str(part).encode("utf-8"))
        digest.update(b"\x00")
    return digest.hexdigest()


def build_match(query):
    """An FTS5 query for a natural-language question, or None if it is empty.

    Every token becomes a prefix term joined with OR, so "budget decisions"
    finds passages containing either word and ranks the ones with both higher.
    Tokens are stripped to `[0-9a-z]`, so no FTS5 operators can leak in.
    """
    words = [word for word in _WORD.findall((query or "").lower()) if word not in _STOPWORDS]
    seen = []
    for word in words:
        if word not in seen:
            seen.append(word)
    if not seen:
        return None
    return " OR ".join(f"{word}*" for word in seen[:12])


def _snippet(text, query, width=170):
    """A short window around the first query word, for the results list."""
    lowered = (text or "").lower()
    position = -1
    for word in _WORD.findall((query or "").lower()):
        if word in _STOPWORDS:
            continue
        position = lowered.find(word)
        if position != -1:
            break
    if position == -1:
        return (text or "")[:width].strip() + ("…" if len(text or "") > width else "")
    start = max(0, position - width // 3)
    end = min(len(text), start + width)
    return ("…" if start else "") + text[start:end].strip() + ("…" if end < len(text) else "")


class LibraryIndex:
    """SQLite FTS5 index of passages, with a LIKE fallback if FTS5 is missing."""

    def __init__(self, path=None):
        if path is None:
            import settings_store

            path = os.path.join(settings_store.config_dir(), "index.sqlite3")
        self.path = path
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA busy_timeout=5000")
        self._fts = False
        self._create_schema()

    def _create_schema(self):
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS chunks ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " recording_id TEXT NOT NULL,"
            " kind TEXT NOT NULL,"
            " ord INTEGER NOT NULL,"
            " heading TEXT NOT NULL DEFAULT '',"
            " text TEXT NOT NULL,"
            " recorded_at TEXT NOT NULL DEFAULT '',"
            " UNIQUE(recording_id, kind, ord))"
        )
        self._db.execute("CREATE INDEX IF NOT EXISTS chunks_by_recording ON chunks(recording_id)")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS indexed ("
            " recording_id TEXT PRIMARY KEY,"
            " fingerprint TEXT NOT NULL,"
            " indexed_at TEXT NOT NULL DEFAULT '')"
        )
        try:
            self._db.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5("
                " text, heading, content='chunks', content_rowid='id',"
                ' tokenize="unicode61 remove_diacritics 2")'
            )
            self._db.executescript(
                """
                CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
                  INSERT INTO chunks_fts(rowid, text, heading) VALUES (new.id, new.text, new.heading);
                END;
                CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
                  INSERT INTO chunks_fts(chunks_fts, rowid, text, heading)
                    VALUES ('delete', old.id, old.text, old.heading);
                END;
                CREATE TRIGGER IF NOT EXISTS chunks_au AFTER UPDATE ON chunks BEGIN
                  INSERT INTO chunks_fts(chunks_fts, rowid, text, heading)
                    VALUES ('delete', old.id, old.text, old.heading);
                  INSERT INTO chunks_fts(rowid, text, heading) VALUES (new.id, new.text, new.heading);
                END;
                """
            )
            self._fts = True
        except sqlite3.OperationalError:
            # A Python built against a SQLite without FTS5 still gets search,
            # just without ranking. Everything else in the app works.
            self._fts = False
        self._db.commit()

    @property
    def has_fts(self):
        return self._fts

    # -- writing --
    def _sources(self, detail, note):
        """[(kind, heading, text)] for one recording."""
        import content

        sources = []
        if detail:
            summary = content.summary_markdown(detail)
            if summary.strip():
                sources.append(("summary", "Summary", summary))
            mindmap = content.mindmap_text(detail)
            if mindmap.strip():
                sources.append(("mindmap", "Mind map", mindmap))
            transcript = content.transcript_text(detail)
            if transcript.strip():
                sources.append(("transcript", "Transcript", transcript))
        if (note or "").strip():
            sources.append(("note", "Your note", note))
        return sources

    def index_recording(self, recording_id, detail, title="", recorded_at="", note="", force=False):
        """Replace every passage for one recording, unless nothing changed.

        Returns how many passages were stored; 0 means "already current", which
        is what makes a startup backfill incremental.
        """
        if not recording_id:
            return 0
        recording_id = str(recording_id)
        stamp = fingerprint(detail, title, recorded_at, note)
        with self._lock:
            if not force:
                row = self._db.execute(
                    "SELECT fingerprint FROM indexed WHERE recording_id = ?", (recording_id,)
                ).fetchone()
                if row and row[0] == stamp:
                    return 0

        rows = []
        for kind, heading, text in self._sources(detail, note):
            for ord_, chunk in enumerate(split_chunks(text)):
                rows.append(
                    (recording_id, kind, ord_, f"{heading}: {title}".strip(": "), chunk, recorded_at or "")
                )
        with self._lock:
            self._db.execute("DELETE FROM chunks WHERE recording_id = ?", (recording_id,))
            if rows:
                self._db.executemany(
                    "INSERT OR REPLACE INTO chunks"
                    " (recording_id, kind, ord, heading, text, recorded_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    rows,
                )
            self._db.execute(
                "INSERT INTO indexed (recording_id, fingerprint, indexed_at) VALUES (?, ?, ?)"
                " ON CONFLICT(recording_id) DO UPDATE SET"
                " fingerprint = excluded.fingerprint, indexed_at = excluded.indexed_at",
                (recording_id, stamp, datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )
            self._db.commit()
        return len(rows)

    def prune(self, keep_ids):
        """Drop passages for recordings that no longer exist in Pocket."""
        keep = {str(i) for i in (keep_ids or ())}
        with self._lock:
            existing = {
                row[0] for row in self._db.execute("SELECT DISTINCT recording_id FROM chunks")
            }
            stale = existing - keep
            if not stale:
                return 0
            self._db.executemany(
                "DELETE FROM chunks WHERE recording_id = ?", [(rec,) for rec in stale]
            )
            self._db.executemany(
                "DELETE FROM indexed WHERE recording_id = ?", [(rec,) for rec in stale]
            )
            self._db.commit()
        return len(stale)

    def clear(self):
        with self._lock:
            self._db.execute("DELETE FROM chunks")
            self._db.execute("DELETE FROM indexed")
            self._db.commit()

    # -- reading --
    def search(self, query, limit=12):
        """Ranked passages for `query`: dicts with recording_id, kind, text, snippet."""
        match = build_match(query)
        if not match:
            return []
        limit = max(1, int(limit or 12))
        with self._lock:
            if self._fts:
                rows = self._db.execute(
                    "SELECT c.recording_id, c.kind, c.heading, c.text, c.recorded_at,"
                    " bm25(chunks_fts) AS score"
                    " FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid"
                    " WHERE chunks_fts MATCH ? ORDER BY score LIMIT ?",
                    (match, limit),
                ).fetchall()
            else:
                like = f"%{(query or '').strip().lower()}%"
                rows = self._db.execute(
                    "SELECT recording_id, kind, heading, text, recorded_at, 0.0"
                    " FROM chunks WHERE lower(text) LIKE ? LIMIT ?",
                    (like, limit),
                ).fetchall()
        return [
            {
                "recording_id": recording_id,
                "kind": kind,
                "heading": heading,
                "text": text,
                "recorded_at": recorded_at,
                "score": float(score or 0.0),
                "snippet": _snippet(text, query),
            }
            for recording_id, kind, heading, text, recorded_at, score in rows
        ]

    def count(self):
        with self._lock:
            chunks = int(self._db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0])
            recordings = int(
                self._db.execute("SELECT COUNT(DISTINCT recording_id) FROM chunks").fetchone()[0]
            )
        return chunks, recordings

    def close(self):
        with self._lock:
            self._db.close()
