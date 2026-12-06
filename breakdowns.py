"""Break a recording down properly: chunk long transcripts, synthesize, cache.

The viewer used to send one blob to the provider and hope it fit: a summary if
Pocket had one, otherwise the whole transcript, with no length handling at all.
That made long recordings produce a thinner answer than the model could give,
and every repeat click paid for the same tokens again.

This module is the pipeline between the UI and `llm_client`:

* short recordings go out in one request (unchanged shape, streamed if asked);
* long transcripts are split into parts, each part is condensed, and the
  condensed notes are synthesized with the normal three-section rules;
* the finished text is cached by a hash of provider + model + effort + prompt
  version + source, so switching away and back, or comparing models, does not
  re-buy an answer that was already produced.

The cache is derived data in its own SQLite file; deleting it only costs money,
never notes.
"""
import hashlib
import os
import sqlite3
import threading
from datetime import datetime, timezone

import library_index
import llm_client

# Bump when SYSTEM_RULES / TASK / chunk rules change: old cached answers were
# produced under different instructions and should not be served as new.
RULES_VERSION = "3"

# Up to this many characters, one request is both cheaper and better: the model
# sees the whole thing rather than someone's condensation of it.
SINGLE_CALL_CHARS = 9000
CHUNK_CHARS = 7000
MAX_CHUNK_CHARS = 24000
MAX_CHUNKS = 12
OVERLAP_CHARS = 200


def cache_key(spec, source, rules_version=RULES_VERSION):
    """A stable key for one (provider, model, effort, rules, source) answer."""
    digest = hashlib.sha256()
    for part in (
        rules_version,
        spec.get("provider") or "",
        spec.get("model") or "",
        spec.get("effort") or "",
        source or "",
    ):
        digest.update(str(part).encode("utf-8"))
        digest.update(b"\x00")
    return digest.hexdigest()


def plan(source, target_chunks=MAX_CHUNKS):
    """Passages to condense before the final synthesis.

    Emerging from `split_chunks` with more parts than the target grows the part
    size instead of dropping the tail: the end of a meeting is where the action
    items live.
    """
    text = (source or "").strip()
    if len(text) <= SINGLE_CALL_CHARS:
        return [text] if text else []
    size = CHUNK_CHARS
    chunks = library_index.split_chunks(text, size, OVERLAP_CHARS)
    while len(chunks) > target_chunks and size < MAX_CHUNK_CHARS:
        size = min(size * 2, MAX_CHUNK_CHARS)
        chunks = library_index.split_chunks(text, size, OVERLAP_CHARS)
    return chunks


class BreakdownCache:
    """Finished breakdowns keyed by what produced them."""

    def __init__(self, path=None):
        if path is None:
            import settings_store

            path = os.path.join(settings_store.config_dir(), "breakdowns.sqlite3")
        self.path = path
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS answers ("
            " key TEXT PRIMARY KEY,"
            " provider TEXT NOT NULL DEFAULT '',"
            " model TEXT NOT NULL DEFAULT '',"
            " effort TEXT NOT NULL DEFAULT '',"
            " source_chars INTEGER NOT NULL DEFAULT 0,"
            " text TEXT NOT NULL,"
            " created_at TEXT NOT NULL)"
        )
        self._db.commit()

    def get(self, key):
        with self._lock:
            row = self._db.execute("SELECT text FROM answers WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def put(self, key, spec, source, text):
        with self._lock:
            self._db.execute(
                "INSERT INTO answers (key, provider, model, effort, source_chars, text, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(key) DO UPDATE SET text = excluded.text, created_at = excluded.created_at",
                (
                    key,
                    spec.get("provider") or "",
                    spec.get("model") or "",
                    spec.get("effort") or "",
                    len(source or ""),
                    text,
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                ),
            )
            self._db.commit()

    def count(self):
        with self._lock:
            return int(self._db.execute("SELECT COUNT(*) FROM answers").fetchone()[0])

    def clear(self):
        with self._lock:
            removed = int(self._db.execute("SELECT COUNT(*) FROM answers").fetchone()[0])
            self._db.execute("DELETE FROM answers")
            self._db.commit()
            return removed

    def close(self):
        with self._lock:
            self._db.close()


def run(config, source, on_delta=None, on_progress=None, cancel=None, refresh=False, cache=None):
    """Produce a breakdown for `source`, streaming it when `on_delta` is given.

    Returns (text, from_cache). Raises llm_client.LLMError (or Cancelled) with
    a message the UI can show as-is.
    """
    text_source = (source or "").strip()
    if not text_source:
        raise llm_client.LLMError(
            "This recording has no summary or transcript yet, so there is nothing to break down."
        )
    spec = llm_client.resolve(config)
    key = cache_key(spec, text_source)
    store = cache or BreakdownCache()
    try:
        if not refresh:
            hit = store.get(key)
            if hit:
                if on_progress:
                    on_progress("Loaded the breakdown saved for this exact recording and model")
                if on_delta:
                    on_delta(hit)
                return hit, True

        chunks = plan(text_source)
        if len(chunks) <= 1:
            text = llm_client.breakdown_summary(
                config, chunks[0] if chunks else text_source, on_delta=on_delta, cancel=cancel
            )
        else:
            partials = []
            total = len(chunks)
            for number, chunk in enumerate(chunks, 1):
                if cancel is not None and cancel.is_set():
                    raise llm_client.Cancelled()
                if on_progress:
                    on_progress(f"Reading part {number} of {total}")
                summary = llm_client.summarize_chunk(config, chunk, number, total)
                partials.append(f"Part {number} of {total}:\n{summary}")
            condensed = (
                "Condensed notes from a long recording, in order. Treat them as the source material.\n\n"
                + "\n\n".join(partials)
            )
            if on_progress:
                on_progress("Writing the final breakdown")
            text = llm_client.breakdown_summary(
                config, condensed, on_delta=on_delta, cancel=cancel
            )

        store.put(key, spec, text_source, text)
        return text, False
    finally:
        if cache is None:
            store.close()
