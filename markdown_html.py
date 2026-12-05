"""Markdown -> HTML for the library archive export.

Reuses markdown_view's parser, so the archive renders exactly the blocks the
app renders (headings, lists, task lists, quotes, code, tables, rules, links)
instead of a second, drifting interpretation of the same text.
"""
import html

from markdown_view import parse_markdown

_INLINE_TAGS = (("code", "code"), ("bold", "strong"), ("italic", "em"), ("strike", "del"))


def _inline_html(runs):
    pieces = []
    for text, styles, url in runs:
        piece = html.escape(text)
        for style, tag in _INLINE_TAGS:
            if style in styles:
                piece = f"<{tag}>{piece}</{tag}>"
        if url:
            piece = f'<a href="{html.escape(url, quote=True)}">{piece}</a>'
        pieces.append(piece)
    return "".join(pieces)


def _list_depth(kind, block):
    return block[2] if kind == "task" else block[1]


def to_html(text):
    """A fragment of HTML for `text`; the caller supplies the page around it."""
    parts = []
    open_lists = []

    def close_lists(keep=0):
        while len(open_lists) > keep:
            parts.append(f"</{open_lists.pop()}>")

    for block in parse_markdown(text):
        kind = block[0]
        if kind in ("bullet", "task", "ordered"):
            depth = _list_depth(kind, block) + 1
            tag = "ol" if kind == "ordered" else "ul"
            close_lists(depth)
            while len(open_lists) < depth:
                open_lists.append(tag)
                parts.append(f"<{tag}>")
            if kind == "task":
                checked = " checked" if block[1] else ""
                inner = _inline_html(block[3])
                parts.append(
                    f'<li class="task"><input type="checkbox" disabled{checked}> '
                    f"<span>{inner}</span></li>"
                )
            elif kind == "ordered":
                parts.append(f"<li>{_inline_html(block[3])}</li>")
            else:
                parts.append(f"<li>{_inline_html(block[2])}</li>")
            continue

        close_lists()
        if kind == "heading":
            level = min(block[1], 3)
            parts.append(f"<h{level}>{_inline_html(block[2])}</h{level}>")
        elif kind == "para":
            body = "<br>".join(_inline_html([run]) for run in block[1])
            parts.append(f"<p>{body}</p>")
        elif kind == "quote":
            parts.append(f"<blockquote>{_inline_html(block[1])}</blockquote>")
        elif kind == "code":
            parts.append(f"<pre><code>{html.escape(block[1])}</code></pre>")
        elif kind == "rule":
            parts.append("<hr>")
        elif kind == "table":
            rows = block[1]
            head = rows[0][1] if rows and rows[0][0] else None
            body = rows[1:] if head else rows
            pieces = ["<table>"]
            if head:
                pieces.append("<thead><tr>")
                pieces.extend(f"<th>{html.escape(cell)}</th>" for cell in head)
                pieces.append("</tr></thead>")
            pieces.append("<tbody>")
            for _is_header, cells in body:
                pieces.append("<tr>")
                pieces.extend(f"<td>{html.escape(cell)}</td>" for cell in cells)
                pieces.append("</tr>")
            pieces.append("</tbody></table>")
            parts.append("".join(pieces))
    close_lists()
    return "\n".join(parts)
