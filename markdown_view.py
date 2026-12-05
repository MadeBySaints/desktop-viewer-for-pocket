"""Markdown rendering for the viewer's reading panes.

Pocket summaries and the Gemini breakdown arrive as markdown, and Tk's Text
widget knows nothing about it. `parse_markdown` turns the subset those two
sources actually emit into blocks of styled runs (pure, so the tests cover it
without a display); `render` paints a Text widget from those blocks with tags.

Deliberately not a full CommonMark implementation: no reference links, no HTML,
no emphasis nesting inside link text.
"""
import re
import webbrowser

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*$")
_BULLET = re.compile(r"^(\s*)[-*+]\s+(.*)$")
_ORDERED = re.compile(r"^(\s*)(\d{1,3})[.)]\s+(.*)$")
_RULE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_QUOTE = re.compile(r"^\s*>\s?(.*)$")
_FENCE = re.compile(r"^\s*(```|~~~)\s*([\w+-]*)\s*$")
_TASK = re.compile(r"^\[(?P<done>[ xX])\]\s+(?P<text>.*)$")
_TABLE_ROW = re.compile(r"^\s*\|(.+)\|\s*$")
_TABLE_DIVIDER = re.compile(r"^:?-{2,}:?$")

_INLINE = re.compile(
    r"`(?P<code>[^`]+)`"
    r"|\[(?P<label>[^\]]+)\]\((?P<url>[^)\s]+)\)"
    r"|~~(?P<strike>[^~\n]+)~~"
    r"|\*\*(?P<bold>.+?)\*\*"
    r"|(?<![0-9A-Za-z_])__(?P<bold2>.+?)__(?![0-9A-Za-z_])"
    r"|(?<![0-9A-Za-z_])\*(?P<italic>[^*\n]+)\*(?![0-9A-Za-z_])"
    r"|(?<![0-9A-Za-z_])_(?P<italic2>[^_\n]+)_(?![0-9A-Za-z_])"
    r"|(?P<bare>https?://[^\s<>)\]]+)"
)

# Group name -> run style. Link-like groups also carry a URL.
_STYLES = {
    "code": ("code",),
    "label": ("link",),
    "strike": ("strike",),
    "bold": ("bold",),
    "bold2": ("bold",),
    "italic": ("italic",),
    "italic2": ("italic",),
    "bare": ("link",),
}

# Only glyphs that Segoe UI / Georgia actually carry: Tk has no font fallback,
# so an exotic bullet renders as a hollow box.
BULLETS = ("\u2022", "\u00b7", "\u2013")
RULE = "\u2014" * 18
QUOTE_BAR = "|"


def inline_runs(text):
    """Split one line into (text, styles, url) runs."""
    text = text or ""
    runs = []
    position = 0
    for match in _INLINE.finditer(text):
        if match.start() > position:
            runs.append((text[position:match.start()], (), None))
        for name, styles in _STYLES.items():
            value = match.group(name)
            if value is None:
                continue
            if name == "label":
                runs.append((value, ("link",), match.group("url")))
            elif name == "bare":
                runs.append((value, ("link",), value))
            else:
                runs.append((value, styles, None))
            break
        position = match.end()
    if position < len(text):
        runs.append((text[position:], (), None))
    return runs


def _depth(indent):
    return min(len(indent.replace("\t", "    ")) // 2, 3)


def parse_markdown(text):
    """Markdown text -> blocks. Each block is a tuple whose first item is one of
    para, heading, bullet, ordered, quote, code, table or rule."""
    blocks = []
    paragraph = []
    table = []
    code_lines = None
    fence = ""

    def flush_paragraph():
        if paragraph:
            blocks.append(("para", inline_runs("\n".join(paragraph))))
            paragraph.clear()

    def flush_table():
        if table:
            blocks.append(("table", list(table)))
            table.clear()

    def flush_all():
        flush_paragraph()
        flush_table()

    for raw in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if code_lines is not None:
            if raw.strip().startswith(fence):
                blocks.append(("code", "\n".join(code_lines)))
                code_lines = None
            else:
                code_lines.append(raw)
            continue

        fence_match = _FENCE.match(raw)
        if fence_match:
            flush_all()
            fence = fence_match.group(1)
            code_lines = []
            continue

        if not raw.strip():
            flush_all()
            continue

        row = _TABLE_ROW.match(raw)
        if row:
            flush_paragraph()
            cells = [cell.strip() for cell in row.group(1).split("|")]
            if any(cells) and all(_TABLE_DIVIDER.match(cell) for cell in cells if cell):
                # The divider row only marks the row above it as the header.
                if table:
                    table[-1] = (True, table[-1][1])
                continue
            table.append((False, cells))
            continue

        flush_table()

        heading = _HEADING.match(raw)
        if heading:
            flush_paragraph()
            blocks.append(("heading", len(heading.group(1)), inline_runs(heading.group(2))))
            continue
        if _RULE.match(raw):
            flush_paragraph()
            blocks.append(("rule",))
            continue
        bullet = _BULLET.match(raw)
        if bullet:
            flush_paragraph()
            depth = _depth(bullet.group(1))
            item = bullet.group(2)
            task = _TASK.match(item)
            if task:
                blocks.append(
                    ("task", task.group("done").lower() == "x", depth, inline_runs(task.group("text")))
                )
            else:
                blocks.append(("bullet", depth, inline_runs(item)))
            continue
        ordered = _ORDERED.match(raw)
        if ordered:
            flush_paragraph()
            blocks.append(
                ("ordered", _depth(ordered.group(1)), int(ordered.group(2)), inline_runs(ordered.group(3)))
            )
            continue
        quote = _QUOTE.match(raw)
        if quote:
            flush_paragraph()
            blocks.append(("quote", inline_runs(quote.group(1))))
            continue
        paragraph.append(raw.strip())

    if code_lines is not None:  # unterminated fence: keep the text instead of dropping it
        blocks.append(("code", "\n".join(code_lines)))
    flush_all()
    return blocks


def _run_tag(widget, fonts, size, styles, background=None):
    if "code" in styles:
        family, size = fonts["mono"], max(size - 1, 7)
    else:
        family = fonts["sans"]
    weight = "bold" if "bold" in styles else "normal"
    slant = "italic" if "italic" in styles else "roman"
    name = "md_run_%s_%d_%s_%s%s%s" % (
        family.replace(" ", ""),
        size,
        weight[0],
        slant[0],
        "c" if background else "",
        "s" if "strike" in styles else "",
    )
    widget.tag_configure(name, font=(family, size, weight, slant))
    if background:
        widget.tag_configure(name, background=background)
    if "strike" in styles:
        widget.tag_configure(name, overstrike=True)
    return name


def render(widget, text, palette, fonts, placeholder=False, on_link=None):
    """Paint `text` as markdown into a Text widget, leaving it read-only."""
    base = fonts.get("size", 10)
    sans, serif, mono = fonts["sans"], fonts["serif"], fonts["mono"]
    widget.configure(state="normal")
    widget.delete("1.0", "end")

    body_fg = palette["muted_fg"] if placeholder else palette["text_fg"]
    widget.tag_configure("md_body", foreground=body_fg, font=(sans, base),
                         lmargin1=2, lmargin2=2, spacing1=2, spacing3=8)
    widget.tag_configure("md_h1", foreground=palette["gold"], font=(serif, base + 8, "bold"),
                         spacing1=14, spacing3=8)
    widget.tag_configure("md_h2", foreground=palette["gold"], font=(serif, base + 4, "bold"),
                         spacing1=14, spacing3=6)
    widget.tag_configure("md_h3", foreground=palette["gold"], font=(sans, base + 1, "bold"),
                         spacing1=12, spacing3=4)
    widget.tag_configure("md_code", foreground=palette["text_fg"], background=palette["code_bg"],
                         font=(mono, max(base - 1, 7)), lmargin1=12, lmargin2=12, rmargin=8,
                         spacing1=8, spacing3=10)
    widget.tag_configure("md_table", foreground=palette["fg"], font=(mono, max(base - 1, 7)),
                         lmargin1=12, lmargin2=12, spacing3=2)
    widget.tag_configure("md_table_head", foreground=palette["gold"],
                         font=(mono, max(base - 1, 7), "bold"), lmargin1=12, lmargin2=12,
                         spacing1=6, spacing3=2)
    widget.tag_configure("md_quote", foreground=palette["muted_fg"], font=(sans, base, "italic"),
                         lmargin1=18, lmargin2=18, spacing3=6)
    widget.tag_configure("md_rule", foreground=palette["rule"], spacing1=10, spacing3=10)
    widget.tag_configure("md_marker", foreground=palette["muted_fg"] if placeholder else palette["gold"],
                         font=(sans, base, "bold"))

    blocks = parse_markdown(text)
    if not blocks:
        widget.insert("end", (text or "").strip() or "(empty)", ("md_body",))
        _finish(widget)
        return

    link_count = 0

    def insert_runs(runs, base_tags):
        nonlocal link_count
        for value, styles, url in runs:
            tags = list(base_tags)
            if styles:
                tags.append(
                    _run_tag(widget, fonts, base, styles, palette["code_bg"] if "code" in styles else None)
                )
            if url:
                link_count += 1
                name = "md_link_%d" % link_count
                widget.tag_configure(name, foreground=palette["gold"], underline=True)
                widget.tag_bind(name, "<Button-1>", lambda _event, target=url: _open(target, on_link))
                tags.append(name)
            widget.insert("end", value, tuple(tags))

    for block in blocks:
        kind = block[0]
        if kind == "heading":
            tags = ("md_h%d" % min(block[1], 3),)
            insert_runs(block[2], tags)
            widget.insert("end", "\n", tags)
        elif kind == "para":
            insert_runs(block[1], ("md_body",))
            widget.insert("end", "\n", ("md_body",))
        elif kind == "task":
            done, depth = block[1], block[2]
            name = "md_task_%d" % depth
            left = 6 + depth * 18
            widget.tag_configure(name, lmargin1=left, lmargin2=left + 22, spacing3=4)
            widget.insert("end", "[x]  " if done else "[ ]  ", (name, "md_marker"))
            insert_runs(block[3], (name,))
            widget.insert("end", "\n", (name,))
        elif kind == "bullet":
            depth = block[1]
            name = "md_bullet_%d" % depth
            left = 6 + depth * 18
            widget.tag_configure(name, lmargin1=left, lmargin2=left + 16, spacing3=4)
            widget.insert("end", BULLETS[depth] + "  ", (name, "md_marker"))
            insert_runs(block[2], (name,))
            widget.insert("end", "\n", (name,))
        elif kind == "ordered":
            depth, number = block[1], block[2]
            name = "md_number_%d" % depth
            left = 6 + depth * 18
            widget.tag_configure(name, lmargin1=left, lmargin2=left + 20, spacing3=4)
            widget.insert("end", "%d.  " % number, (name, "md_marker"))
            insert_runs(block[3], (name,))
            widget.insert("end", "\n", (name,))
        elif kind == "quote":
            widget.insert("end", QUOTE_BAR + "  ", ("md_quote", "md_marker"))
            insert_runs(block[1], ("md_quote",))
            widget.insert("end", "\n", ("md_quote",))
        elif kind == "code":
            widget.insert("end", block[1] + "\n", ("md_code",))
        elif kind == "table":
            _insert_table(widget, block[1])
        elif kind == "rule":
            widget.insert("end", RULE + "\n", ("md_rule",))

    _finish(widget)


def _insert_table(widget, rows):
    columns = max(len(cells) for _is_header, cells in rows)
    widths = [0] * columns
    for _is_header, cells in rows:
        for index, cell in enumerate(cells):
            widths[index] = max(widths[index], len(cell))
    for is_header, cells in rows:
        padded = list(cells) + [""] * (columns - len(cells))
        line = "   ".join(cell.ljust(width) for cell, width in zip(padded, widths))
        widget.insert("end", line + "\n", ("md_table_head" if is_header else "md_table",))


def _runs_plain(runs):
    return "".join(text for text, _styles, _url in runs)


def to_plain(text):
    """Markdown -> readable plain text, for clipboard and .txt exports."""
    lines = []
    for block in parse_markdown(text):
        kind = block[0]
        if kind == "heading":
            lines.append(_runs_plain(block[2]))
        elif kind == "para":
            lines.append(_runs_plain(block[1]))
        elif kind == "task":
            lines.append("  " * block[2] + ("[x] " if block[1] else "[ ] ") + _runs_plain(block[3]))
        elif kind == "bullet":
            lines.append("  " * block[1] + "- " + _runs_plain(block[2]))
        elif kind == "ordered":
            lines.append("  " * block[1] + "%d. " % block[2] + _runs_plain(block[3]))
        elif kind == "quote":
            lines.append("> " + _runs_plain(block[1]))
        elif kind == "code":
            lines.append(block[1])
        elif kind == "table":
            for _is_header, cells in block[1]:
                lines.append(" | ".join(cells))
        elif kind == "rule":
            lines.append("----")
    return "\n".join(lines).strip()


def _finish(widget):
    widget.configure(state="disabled")
    widget.yview_moveto(0.0)


def _open(url, on_link):
    if on_link:
        on_link(url)
    else:
        webbrowser.open(url)
