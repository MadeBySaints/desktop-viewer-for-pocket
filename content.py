"""Pure helpers for turning a Pocket recording payload into text.

Deliberately free of Tk and of network access: the viewer, the library
exporter, the search cache and the tests all render content through here, so
"what the Summary tab shows" and "what an export contains" can't drift apart.
"""
import json
import os

_INVALID_FILENAME_CHARS = '<>:"/\\|?*'


def latest_summarization(detail):
    summaries = (detail or {}).get("summarizations") or {}
    if not isinstance(summaries, dict) or not summaries:
        return None
    candidates = [s for s in summaries.values() if isinstance(s, dict)]
    if not candidates:
        return None
    return max(candidates, key=lambda s: s.get("updatedAt") or "")


def summarization_status(detail):
    summary = latest_summarization(detail)
    return summary.get("processingStatus") if summary else "not started"


# Pocket keeps working on a recording after it lands in the library; these are
# the states where waiting and re-fetching is the right thing to do.
_PROCESSING_STATES = ("running", "processing", "pending", "queued", "in_progress")


def is_processing(detail):
    return str(summarization_status(detail)).lower() in _PROCESSING_STATES


def summary_status_label(detail):
    """Short human status for the reading pane."""
    status = str(summarization_status(detail))
    if status == "completed":
        return "summary ready"
    if status.lower() in _PROCESSING_STATES:
        return "summary processing"
    if status == "not started":
        return "no summary yet"
    return "summary " + status


def summary_markdown(detail):
    summary = latest_summarization(detail)
    if summary and summary.get("processingStatus") == "completed":
        return ((summary.get("v2") or {}).get("summary") or {}).get("markdown", "") or ""
    return ""


def mindmap_nodes(detail):
    summary = latest_summarization(detail)
    if summary and summary.get("processingStatus") == "completed":
        return ((summary.get("v2") or {}).get("mindMap") or {}).get("nodes") or []
    return []


def flatten_mindmap(nodes, depth=0):
    lines = []
    for node in nodes or []:
        node = node if isinstance(node, dict) else {}
        label = node.get("label") or node.get("text") or node.get("title") or ""
        lines.append("  " * depth + f"- {label}")
        lines.extend(flatten_mindmap(node.get("children") or [], depth + 1))
    return lines


def mindmap_text(detail):
    return "\n".join(flatten_mindmap(mindmap_nodes(detail)))


def transcript_text(detail):
    return ((detail or {}).get("transcript") or {}).get("text") or ""


def notes_text(tags, note):
    tags = [t for t in (tags or []) if t]
    return (f"Tags: {', '.join(tags)}\n\n" if tags else "") + (note or "")


_BREAKDOWN_SEP = "\n\n### AI Breakdown\n\n"


def _with_breakdown(body, breakdown):
    return body + _BREAKDOWN_SEP + breakdown if breakdown else body


def summary_display(detail, breakdown=""):
    """The Summary tab's text: summary (or its status) plus any stored AI breakdown."""
    markdown = summary_markdown(detail)
    if markdown:
        body = markdown
    elif latest_summarization(detail) is None:
        body = "(no summary yet - status: not started)"
    else:
        body = f"(no summary yet - status: {summarization_status(detail)})"
    return _with_breakdown(body, breakdown)


def raw_json(detail):
    return json.dumps(detail or {}, indent=2)


def export_text(key, detail, record=None):
    """Plain text for one content tab, built from the payload and the local
    record (note, tags, AI breakdown) rather than from widgets - so a single
    export, a library dump and the UI all show the same thing."""
    record = record or {}
    if key == "Summary":
        return _with_breakdown(summary_markdown(detail), record.get("breakdown") or "").strip()
    if key == "Transcript":
        return transcript_text(detail).strip()
    if key == "Mind Map":
        return mindmap_text(detail).strip()
    if key == "Notes":
        return notes_text(record.get("tags"), record.get("note")).strip()
    if key == "Raw JSON":
        return raw_json(detail).strip()
    return ""


def sanitize_filename(name):
    cleaned = "".join(c for c in (name or "") if c not in _INVALID_FILENAME_CHARS).strip()
    return cleaned or "untitled"


def unique_path(path):
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f"{root} ({n}){ext}"):
        n += 1
    return f"{root} ({n}){ext}"


def search_text(detail, title=""):
    """Everything in a recording that search should be able to match beyond
    its title and local notes: the summary, transcript and mind map."""
    parts = [title or "", summary_markdown(detail), transcript_text(detail), mindmap_text(detail)]
    return "\n".join(part for part in parts if part).lower()


# --- audio spike: is there anything playable in the API payload? ---
_AUDIO_KEY_HINTS = ("audio", "media", "mp3", "m4a", "wav", "ogg", "opus", "download")
_AUDIO_EXTENSIONS = (".mp3", ".m4a", ".wav", ".ogg", ".opus", ".aac", ".flac")


def find_audio_candidates(detail, limit=5):
    """Return [(json path, url)] for URL-looking values that might be playable.

    Pocket's public API is documented for summaries/transcripts; whether it
    exposes the original audio is unknown, so this looks at the real payload
    instead of guessing.
    """
    found = []

    def walk(node, path):
        if len(found) >= limit:
            return
        if isinstance(node, dict):
            for key, value in node.items():
                walk(value, f"{path}.{key}" if path else str(key))
        elif isinstance(node, list):
            for value in node:
                walk(value, path)
        elif isinstance(node, str) and node.startswith(("http://", "https://")):
            lowered_path = path.lower()
            lowered_url = node.lower().split("?")[0]
            if any(hint in lowered_path for hint in _AUDIO_KEY_HINTS) or lowered_url.endswith(_AUDIO_EXTENSIONS):
                found.append((path, node))

    walk(detail or {}, "")
    return found
