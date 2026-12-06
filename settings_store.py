"""Per-user config storage for Desktop Viewer for Pocket.

Keys and local-only data (hidden recordings, notes/tags) live outside the
app's install directory so the app can be distributed/shared without
carrying anyone's secrets, and so multiple users on the same machine (or a
reinstalled/updated exe) don't lose their settings.

Windows: %APPDATA%\\DesktopViewerForPocket\\
Other:   ~/.config/DesktopViewerForPocket/

Records start at schema version 2, where notes/tags/hidden state live in a
single `records` map keyed by recording id (see sync_client.py for the record
shape). They are stored in `library.sqlite3` (see record_store.py); the old
`data.json` document is imported once and then retired as
`data.json.migrated`, so an older build can still read it if the user rolls
back. Version 1 JSON files, which kept a `hidden` list plus a `notes` map, are
migrated during that import.
"""
import json
import os
import shutil
import sys

import record_store
import secretbox
from datetime import datetime

from sync_client import FIELD_GROUPS, blank_record, clean_record, now_ts

APP_NAME = "DesktopViewerForPocket"

_CONFIG_DEFAULTS = {
    "pocket_api_key": "",
    # Which assistant answers "Break Down Further". See llm_client.PROVIDERS.
    "llm_provider": "gemini",
    "llm_model": "",  # empty means the provider's default
    "llm_effort": "balanced",
    "llm_base_url": "",  # only used by the local/self-hosted provider
    "llm_custom_base_url": "",  # only used by "Other provider (bring your own)"
    "gemini_api_key": "",
    "gemini_model": "gemini-flash-latest",  # pre-provider field, still read
    "openai_api_key": "",
    "anthropic_api_key": "",
    "deepseek_api_key": "",
    "local_api_key": "",
    "custom_api_key": "",
    "sync_url": "",
    "sync_token": "",
    "theme": "dark",
    "font_size": 10,
}

# Stored encrypted with DPAPI on Windows (see secretbox.py); never synced.
_SECRET_FIELDS = (
    "pocket_api_key",
    "gemini_api_key",
    "openai_api_key",
    "anthropic_api_key",
    "deepseek_api_key",
    "local_api_key",
    "sync_token",
)


def config_dir():
    """The per-user directory holding config.json, data.json, the detail cache
    and logs. Created on demand."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    directory = os.path.join(base, APP_NAME)
    os.makedirs(directory, exist_ok=True)
    return directory


def _config_path():
    return os.path.join(config_dir(), "config.json")


def _data_path():
    return os.path.join(config_dir(), "data.json")


def _db_path():
    return record_store.store_path(config_dir())


def _load(path, defaults):
    if not os.path.exists(path):
        return dict(defaults)
    try:
        with open(path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
    except (json.JSONDecodeError, OSError):
        return dict(defaults)
    merged = dict(defaults)
    merged.update(loaded)
    return merged


def _save(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2)
    # Keep one generation back: notes and tags live in this file and a crash
    # mid-write, or a bad sync, should not be unrecoverable.
    try:
        if os.path.exists(path):
            shutil.copyfile(path, path + ".bak")
    except OSError:
        pass
    os.replace(tmp, path)


def _blank_data():
    return {"version": 2, "records": {}, "lastSyncRev": 0}


def _migrate(data):
    """Upgrade a loaded data.json to schema 2. Old keys are dropped, since the
    records map is now the single source of truth."""
    if data.get("version") == 2 and isinstance(data.get("records"), dict):
        return data
    migrated = _blank_data()
    migrated["lastSyncRev"] = int(data.get("lastSyncRev") or 0)
    records = migrated["records"]

    for rec_id in data.get("hidden") or []:
        if isinstance(rec_id, str):
            # No timestamp: pre-sync data should lose to any real later edit.
            records.setdefault(rec_id, blank_record())["hidden"] = True

    notes = data.get("notes") or {}
    if isinstance(notes, dict):
        for rec_id, note in notes.items():
            if not isinstance(rec_id, str) or not isinstance(note, dict):
                continue
            record = records.setdefault(rec_id, blank_record())
            record["note"] = note.get("note") or ""
            record["tags"] = [str(t) for t in (note.get("tags") or [])]
    return migrated


def load_config():
    cfg = _load(_config_path(), _CONFIG_DEFAULTS)
    for field in _SECRET_FIELDS:
        if isinstance(cfg.get(field), str):
            cfg[field] = secretbox.unprotect(cfg[field])
    return cfg


def save_config(cfg):
    merged = dict(_CONFIG_DEFAULTS)
    merged.update(cfg)
    for field in _SECRET_FIELDS:
        if isinstance(merged.get(field), str):
            merged[field] = secretbox.protect(merged[field])
    _save(_config_path(), merged)


def _import_legacy_file():
    """One-time import of the pre-SQLite `data.json` document.

    Returns the migrated document, or None when there is nothing to import.
    The file is retired either way, so a corrupt one cannot make every launch
    retry the import.
    """
    path = _data_path()
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
    except (json.JSONDecodeError, OSError):
        loaded = None
    _retire_legacy_file("corrupt" if not isinstance(loaded, dict) else "migrated")
    return _migrate(loaded) if isinstance(loaded, dict) else None


def _retire_legacy_file(suffix):
    """Move the JSON document aside. A second one (the old build writing again)
    gets its own name instead of overwriting the first archive."""
    target = f"{_data_path()}.{suffix}"
    if os.path.exists(target):
        target = f"{target}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    try:
        os.replace(_data_path(), target)
    except OSError:
        pass


def _merge_legacy_records(local, legacy):
    """Fold an older build's records into the SQLite store.

    Only a field whose legacy timestamp is strictly newer wins. Records from
    before timestamps existed therefore fill gaps instead of erasing notes the
    user has written since the upgrade - which is what would happen if this
    reused the sync merge (equal, both-missing timestamps pick the incoming
    side).
    """
    merged = {rec_id: dict(record) for rec_id, record in (local or {}).items()}
    for rec_id, record in (legacy or {}).items():
        if not isinstance(rec_id, str) or not rec_id:
            continue
        incoming = clean_record(record)
        current = merged.get(rec_id)
        if current is None:
            merged[rec_id] = incoming
            continue
        current = clean_record(current)
        chosen = dict(current)
        for fields, stamp in FIELD_GROUPS:
            old, new = current.get(stamp), incoming.get(stamp)
            if new and (not old or new > old):
                for field in fields:
                    chosen[field] = incoming[field]
                chosen[stamp] = new
        merged[rec_id] = chosen
    return merged


def load_data():
    """Load records from SQLite, importing a legacy data.json on first run."""
    store = record_store.RecordStore(_db_path())
    try:
        # Applied whenever the file exists, not just on an empty store: the
        # released build still writes data.json, and alternating between the
        # two would otherwise leave notes behind in a file nobody reads again.
        legacy = _import_legacy_file()
        if legacy is not None:
            stored = store.load_all()
            merged = _merge_legacy_records(stored, legacy.get("records") or {})
            if merged != stored:
                store.save_all(merged)
            legacy_rev = int(legacy.get("lastSyncRev") or 0)
            if legacy_rev > int(store.get_meta("lastSyncRev", 0) or 0):
                store.set_meta("lastSyncRev", legacy_rev)
        data = _blank_data()
        data["records"] = store.load_all()
        try:
            data["lastSyncRev"] = int(store.get_meta("lastSyncRev", 0) or 0)
        except (TypeError, ValueError):
            data["lastSyncRev"] = 0
        return data
    finally:
        store.close()


def save_data(data):
    """Persist the whole record map. Undo, restore and sync merges all produce a
    complete map, so writing it as the authoritative state is correct here."""
    data["version"] = 2
    store = record_store.RecordStore(_db_path())
    try:
        store.save_all(data.get("records") or {})
        store.set_meta("lastSyncRev", int(data.get("lastSyncRev") or 0))
    finally:
        store.close()


# ---------- record accessors ----------
# Notes, tags and hidden state all live in data["records"][recording id], so
# every write goes through one place and carries the timestamp the sync
# server needs to resolve conflicts.


def get_record(data, rec_id):
    record = (data.get("records") or {}).get(rec_id)
    return record if isinstance(record, dict) else {}


def is_hidden(data, rec_id):
    return bool(get_record(data, rec_id).get("hidden"))


def get_note(data, rec_id):
    record = get_record(data, rec_id)
    return {"note": record.get("note") or "", "tags": list(record.get("tags") or [])}


def _record_for_update(data, rec_id):
    records = data.setdefault("records", {})
    record = dict(records.get(rec_id) or blank_record())
    records[rec_id] = record
    return record


def set_hidden(data, rec_id, hidden):
    record = _record_for_update(data, rec_id)
    record["hidden"] = bool(hidden)
    record["hiddenAt"] = now_ts()


def set_note(data, rec_id, note, tags):
    """Store a note. Clearing both note and tags keeps the record (with a
    timestamp) so the deletion propagates to other devices on next sync."""
    record = _record_for_update(data, rec_id)
    record["note"] = note or ""
    record["tags"] = [str(t) for t in (tags or [])]
    record["noteAt"] = now_ts()


def get_breakdown(data, rec_id):
    return get_record(data, rec_id).get("breakdown") or ""


def set_breakdown(data, rec_id, text):
    """Store a generated AI breakdown so it survives reselecting the recording,
    a refresh, and a restart (and syncs, since it is part of the record)."""
    record = _record_for_update(data, rec_id)
    record["breakdown"] = text or ""
    record["breakdownAt"] = now_ts()


# ---------- tags ----------


def all_tags(data):
    """{tag: number of recordings using it}, most used first."""
    counts = {}
    for record in (data.get("records") or {}).values():
        for tag in (record or {}).get("tags") or []:
            counts[tag] = counts.get(tag, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0].lower())))


def rename_tag(data, old, new):
    """Rename (or, with an empty `new`, remove) a tag everywhere it is used.

    Stamps noteAt so the change syncs and wins over an older copy on another
    device. Returns the number of recordings changed."""
    new = (new or "").strip()
    changed = 0
    for record in (data.get("records") or {}).values():
        tags = list((record or {}).get("tags") or [])
        if old not in tags:
            continue
        replacement = []
        for tag in tags:
            tag = new if tag == old else tag
            if tag and tag not in replacement:
                replacement.append(tag)
        record["tags"] = replacement
        record["noteAt"] = now_ts()
        changed += 1
    return changed
