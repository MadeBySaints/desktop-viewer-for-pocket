"""Client for the optional self-hosted sync server, plus the record schema and
merge rules shared by settings_store.py and sync_server/sync_server.py.

One record holds everything about a recording that is worth syncing:

    {"hidden": bool, "hiddenAt": <iso ts or None>,
     "note": str, "tags": [str], "noteAt": <iso ts or None>,
     "breakdown": str, "breakdownAt": <iso ts or None>}

Merging is per field, newest timestamp wins. That way two devices changing
different things about the same recording (one hides it, the other edits its
note) both keep their change, instead of whichever device synced last
silently reverting the other.

A cleared note is stored as an empty note *with* a timestamp. That timestamp
is what makes a deletion propagate: without it, the old note on the server
would simply look newer than "no record at all" and reappear on the next pull.

Stdlib only, like the rest of the app.
"""
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone


def now_ts():
    """Timestamp for a local edit. Fixed-width UTC ISO-8601, so string
    comparison matches chronological order everywhere it is used."""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def blank_record():
    return {
        "hidden": False,
        "hiddenAt": None,
        "note": "",
        "tags": [],
        "noteAt": None,
        "breakdown": "",
        "breakdownAt": None,
    }


def clean_record(record):
    """Normalise a record that may have arrived from an older file or the wire."""
    if not isinstance(record, dict):
        return blank_record()
    tags = record.get("tags")
    return {
        "hidden": bool(record.get("hidden")),
        "hiddenAt": record.get("hiddenAt") or None,
        "note": record.get("note") if isinstance(record.get("note"), str) else "",
        "tags": [str(tag) for tag in tags] if isinstance(tags, list) else [],
        "noteAt": record.get("noteAt") or None,
        "breakdown": record.get("breakdown") if isinstance(record.get("breakdown"), str) else "",
        "breakdownAt": record.get("breakdownAt") or None,
    }


# Fields that share one timestamp, so they resolve as a group.
FIELD_GROUPS = (
    (("hidden",), "hiddenAt"),
    (("note", "tags"), "noteAt"),
    (("breakdown",), "breakdownAt"),
)


def merge_record(local, remote):
    """Field-level last-write-wins merge of two records for one recording.

    A field that has never been edited (no timestamp) loses to any real edit,
    which keeps timestamps off pre-upgrade data from beating new changes.
    """
    local, remote = clean_record(local), clean_record(remote)
    merged = blank_record()
    for fields, stamp in FIELD_GROUPS:
        winner = remote if (remote[stamp] or "") >= (local[stamp] or "") else local
        for field in fields:
            merged[field] = winner[field]
        merged[stamp] = winner[stamp]
    return merged


def merge_records(local, remote):
    """Merge two {recording id: record} maps into a new map."""
    merged = {rec_id: dict(rec) for rec_id, rec in (local or {}).items() if isinstance(rec, dict)}
    for rec_id, rec in (remote or {}).items():
        if isinstance(rec_id, str) and rec_id and isinstance(rec, dict):
            merged[rec_id] = merge_record(merged.get(rec_id) or {}, rec)
    return merged


class SyncError(RuntimeError):
    """Raised for any sync failure that should be shown to the user."""


class SyncClient:
    def __init__(self, base_url, token, timeout=15):
        if not base_url or not token:
            raise ValueError("SyncClient requires a base_url and token")
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("sync base_url must start with http:// or https://")
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _request(self, method, path, payload=None):
        data = None
        headers = {"Authorization": f"Bearer {self.token}"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        try:
            # Request() itself rejects malformed URLs, so it belongs in the try.
            req = urllib.request.Request(f"{self.base_url}{path}", data=data, method=method, headers=headers)
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace").strip()[:200]
            if e.code in (401, 403):
                raise SyncError("The sync server rejected the token. Check it in File > Settings.") from None
            raise SyncError(f"Sync server returned HTTP {e.code}{': ' + body if body else ''}") from None
        except (urllib.error.URLError, socket.timeout, TimeoutError) as e:
            raise SyncError(f"Couldn't reach the sync server ({getattr(e, 'reason', e)}).") from None
        except ValueError:
            # e.g. a URL typed without a scheme: urlopen rejects it before any I/O.
            raise SyncError("The sync server URL isn't valid. Use the full https:// address.") from None
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            raise SyncError("The sync server sent a response that wasn't JSON.") from None
        if not isinstance(parsed, dict):
            raise SyncError("Unexpected response from the sync server.")
        return parsed

    def pull(self, since=0):
        """Return (server revision, {recording id: record} changed since `since`)."""
        resp = self._request("GET", f"/v1/sync?since={int(since)}")
        records = resp.get("records")
        return int(resp.get("rev") or 0), records if isinstance(records, dict) else {}

    def push(self, records):
        """Send local records; return (server revision, merged records for what we sent)."""
        resp = self._request("POST", "/v1/sync", {"records": records or {}})
        merged = resp.get("records")
        return int(resp.get("rev") or 0), merged if isinstance(merged, dict) else {}

    def history(self, recording_id, limit=10):
        """Previous versions of one record, newest first: [{rev, storedAt, record}]."""
        path = f"/v1/history?recording_id={urllib.parse.quote(str(recording_id), safe='')}&limit={int(limit)}"
        versions = self._request("GET", path).get("versions")
        return versions if isinstance(versions, list) else []
