"""Export every recording in the library to a folder tree.

The per-recording "Dump All" is for one recording; this is the archive you want
before cancelling Pocket, moving machines, or trusting a home server. Pure
filesystem work, no Tk, so it can be tested and reused.
"""
import html
import os
from datetime import datetime

import content
import markdown_html
import settings_store

# (content key, filename) for each recording folder.
LIBRARY_FILES = (
    ("Summary", "summary.md"),
    ("Transcript", "transcript.txt"),
    ("Mind Map", "mindmap.txt"),
    ("Notes", "notes.md"),
    ("Raw JSON", "raw.json"),
)


def _record_files(detail, record):
    """{content key: text} for every file a recording folder holds."""
    return {key: content.export_text(key, detail, record) for key, _filename in LIBRARY_FILES}


def export_library(recordings, get_detail, local_data, root, include_hidden=False, progress_cb=None):
    """Write each recording into its own dated folder plus a Markdown index.

    `get_detail(recording_id)` should return the detail payload (cache or API).
    Returns (folder, records_written, records_failed, files_written). Per-record
    failures are counted rather than aborting the whole export.
    """
    stamp = datetime.now().strftime("%Y-%m-%d")
    folder = content.unique_path(os.path.join(root, "Library", f"{stamp} - Library"))
    os.makedirs(folder, exist_ok=True)

    rows = []
    cards = []
    written = failed = files = 0
    records = (local_data or {}).get("records") or {}

    for index, rec in enumerate(recordings or [], 1):
        recording_id = rec.get("id")
        if not recording_id:
            continue
        if settings_store.is_hidden(local_data, recording_id) and not include_hidden:
            continue
        title = rec.get("title") or "Untitled"
        if progress_cb:
            progress_cb(index, len(recordings or []), title)
        try:
            detail = get_detail(recording_id) or {}
        except Exception:
            failed += 1
            continue

        date_str = (rec.get("recording_at") or "")[:10] or stamp
        subfolder = content.unique_path(
            os.path.join(folder, content.sanitize_filename(f"{date_str} - {title}"))
        )
        try:
            os.makedirs(subfolder, exist_ok=True)
        except OSError:
            failed += 1
            continue

        payloads = _record_files(detail, records.get(recording_id))
        ok = True
        for key, filename in LIBRARY_FILES:
            body = payloads[key]
            if not body:
                continue
            try:
                with open(os.path.join(subfolder, filename), "w", encoding="utf-8") as handle:
                    handle.write(body + "\n")
            except OSError:
                failed += 1
                ok = False
                break
            files += 1
        if ok:
            written += 1
        rows.append((date_str, title, os.path.basename(subfolder), ok))
        record = records.get(recording_id) or {}
        cards.append(
            {
                "date": date_str,
                "title": title,
                "folder": os.path.basename(subfolder),
                "files": [filename for key, filename in LIBRARY_FILES if payloads[key]],
                "tags": [str(tag) for tag in (record.get("tags") or [])],
                "summary": content.summary_markdown(detail) if ok else "",
                "note": record.get("note") or "",
                "transcript": (content.transcript_text(detail) or "")[:4000] if ok else "",
                "ok": ok,
            }
        )

    index_lines = [
        "# Desktop Viewer for Pocket - library export",
        "",
        f"Exported {datetime.now().strftime('%Y-%m-%d %H:%M')} - {written} recording(s), {files} file(s).",
        "",
    ]
    if failed:
        index_lines += [f"{failed} recording(s) could not be exported (fetch or write error).", ""]
    index_lines += ["| Date | Title | Files |", "|---|---|---|"]
    for date_str, title, name, ok in rows:
        link = name.replace(" ", "%20")
        index_lines.append(f"| {date_str} | {title} | [open]({link}) |" if ok else f"| {date_str} | {title} | (none) |")
    index_lines.insert(2, "[Open the browsable HTML archive](index.html)")
    try:
        with open(os.path.join(folder, "index.md"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(index_lines) + "\n")
    except OSError:
        pass
    _write_index_html(folder, cards, written, files, failed)

    return folder, written, failed, files


_PAGE_STYLE = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { margin: 0; padding: 40px 20px 64px; background: #f5f0e6; color: #2a2433;
       font: 15px/1.6 "Segoe UI", system-ui, sans-serif; }
.wrap { max-width: 860px; margin: 0 auto; }
header h1 { font: 700 30px/1.2 Georgia, serif; color: #7a5612; margin: 0 0 6px; letter-spacing: .3px; }
header p { margin: 0; color: #7b7188; }
article { background: #fffdf8; border: 1px solid #ded3bf; border-radius: 10px;
          padding: 20px 22px; margin: 22px 0; }
article h2 { font: 700 19px/1.3 Georgia, serif; margin: 0 0 4px; }
article h2 a { color: #2a2433; text-decoration: none; }
article h2 a:hover { color: #7a5612; }
.meta { margin: 0 0 12px; color: #7b7188; font-size: 13px; }
.tag { display: inline-block; padding: 1px 8px; margin-right: 4px; border-radius: 999px;
       background: #efe0bd; color: #6b4d10; font-size: 12px; }
h3 { font: 700 16px/1.3 Georgia, serif; color: #7a5612; margin: 18px 0 6px; }
p { margin: 0 0 10px; }
ul, ol { margin: 0 0 12px; padding-left: 22px; }
blockquote { margin: 0 0 12px; padding: 4px 14px; border-left: 3px solid #ded3bf; color: #6a6072; }
pre { background: #f4edde; border-radius: 8px; padding: 12px; overflow: auto; font-size: 13px; }
code { background: #f4edde; border-radius: 4px; padding: 1px 4px; font-size: 13px; }
pre code { background: none; padding: 0; }
table { border-collapse: collapse; margin: 0 0 12px; }
th, td { border: 1px solid #ded3bf; padding: 6px 10px; text-align: left; font-size: 14px; }
th { background: #f0e8d9; }
.task { list-style: none; margin-left: -18px; }
hr { border: 0; border-top: 1px solid #ded3bf; margin: 18px 0; }
details { margin-top: 12px; }
summary { cursor: pointer; color: #7b7188; font-size: 13px; }
.files { margin-top: 12px; font-size: 13px; color: #7b7188; }
.files a { color: #6b4d10; margin-right: 12px; }
footer { margin-top: 32px; color: #7b7188; font-size: 12px; }
"""


def _write_index_html(folder, cards, written, files, failed):
    """A single browsable page for the whole archive: rendered summaries, notes
    and links to the plain files, so the export is readable without the app."""
    parts = [
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>Desktop Viewer for Pocket - library</title>",
        f"<style>{_PAGE_STYLE}</style>",
        '</head><body><div class="wrap">',
        "<header><h1>Pocket library</h1>",
        f"<p>Exported {datetime.now().strftime('%Y-%m-%d %H:%M')} &middot; {written} recording(s), "
        f"{files} file(s)</p></header>",
    ]
    if failed:
        parts.append(f'<p class="meta">{failed} recording(s) could not be exported.</p>')
    for card in cards:
        title = html.escape(card["title"])
        link = html.escape(card["folder"].replace(" ", "%20"))
        tags = "".join(f'<span class="tag">{html.escape(tag)}</span>' for tag in card["tags"])
        parts.append("<article>")
        parts.append(f'<h2><a href="{link}/summary.md">{title}</a></h2>')
        meta = html.escape(card["date"])
        if tags:
            meta += " &middot; " + tags
        parts.append(f'<p class="meta">{meta}</p>')
        if card["summary"]:
            parts.append(markdown_html.to_html(card["summary"]))
        if card["note"]:
            parts.append("<h3>Notes</h3>")
            parts.append(markdown_html.to_html(card["note"]))
        if card["transcript"]:
            parts.append(
                "<details><summary>Transcript (first 4,000 characters)</summary>"
                f"<pre>{html.escape(card['transcript'])}</pre></details>"
            )
        links = "".join(
            f'<a href="{link}/{html.escape(name)}">{html.escape(name)}</a>' for name in card["files"]
        )
        if links:
            parts.append(f'<p class="files">{links}</p>')
        parts.append("</article>")
    parts.append("<footer>Generated by Desktop Viewer for Pocket. Not affiliated with Pocket AI.</footer>")
    parts.append("</div></body></html>")
    try:
        with open(os.path.join(folder, "index.html"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(parts) + "\n")
    except OSError:
        pass
