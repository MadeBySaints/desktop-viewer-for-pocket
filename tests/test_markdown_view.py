import unittest

import markdown_view


class ParseTests(unittest.TestCase):
    def test_heading_levels_and_text(self):
        blocks = markdown_view.parse_markdown("# Title\n\n### Sub heading")
        self.assertEqual(blocks[0][0], "heading")
        self.assertEqual(blocks[0][1], 1)
        self.assertEqual(blocks[0][2][0][0], "Title")
        self.assertEqual(blocks[1][1], 3)
        self.assertEqual(blocks[1][2][0][0], "Sub heading")

    def test_inline_styles(self):
        runs = markdown_view.inline_runs("**bold** and *ital* and `code`")
        styles = {value: style for value, style, _url in runs if style}
        self.assertEqual(styles["bold"], ("bold",))
        self.assertEqual(styles["ital"], ("italic",))
        self.assertEqual(styles["code"], ("code",))

    def test_markdown_link_keeps_its_url(self):
        runs = markdown_view.inline_runs("see [docs](https://example.test/a) now")
        link = next(run for run in runs if run[1] == ("link",))
        self.assertEqual(link[0], "docs")
        self.assertEqual(link[2], "https://example.test/a")

    def test_bare_url_becomes_a_link(self):
        runs = markdown_view.inline_runs("go to https://example.test/x")
        self.assertEqual(runs[-1][1], ("link",))
        self.assertEqual(runs[-1][2], "https://example.test/x")

    def test_snake_case_is_not_italic(self):
        runs = markdown_view.inline_runs("call get_note_fields now")
        self.assertEqual(runs, [("call get_note_fields now", (), None)])

    def test_nested_bullets_and_ordered_items(self):
        blocks = markdown_view.parse_markdown("- one\n  - two\n\n1. first\n2. second")
        self.assertEqual([b[1] for b in blocks if b[0] == "bullet"], [0, 1])
        self.assertEqual([b[2] for b in blocks if b[0] == "ordered"], [1, 2])

    def test_fenced_code_is_kept_verbatim(self):
        blocks = markdown_view.parse_markdown("before\n```python\n# not a heading\nx = 1\n```\nafter")
        code = [b for b in blocks if b[0] == "code"]
        self.assertEqual(code[0][1], "# not a heading\nx = 1")
        self.assertEqual(blocks[0][0], "para")
        self.assertEqual(blocks[-1][0], "para")

    def test_unterminated_fence_keeps_its_text(self):
        self.assertEqual(markdown_view.parse_markdown("```\nabc"), [("code", "abc")])

    def test_rule_and_quote(self):
        blocks = markdown_view.parse_markdown("---\n> quoted line")
        self.assertEqual(blocks[0], ("rule",))
        self.assertEqual(blocks[1][0], "quote")
        self.assertEqual(blocks[1][1][0][0], "quoted line")

    def test_table_marks_its_header_row(self):
        blocks = markdown_view.parse_markdown("| Name | Qty |\n| --- | --- |\n| Nails | 4 |")
        self.assertEqual(blocks[0][0], "table")
        self.assertEqual(blocks[0][1][0], (True, ["Name", "Qty"]))
        self.assertEqual(blocks[0][1][1], (False, ["Nails", "4"]))

    def test_single_newlines_stay_in_one_paragraph(self):
        blocks = markdown_view.parse_markdown("line one\nline two")
        self.assertEqual(len(blocks), 1)
        self.assertIn("line one\nline two", blocks[0][1][0][0])

    def test_task_list_items(self):
        blocks = markdown_view.parse_markdown("- [x] done\n- [ ] todo")
        self.assertEqual(blocks[0], ("task", True, 0, [("done", (), None)]))
        self.assertFalse(blocks[1][1])
        self.assertEqual(blocks[1][3][0][0], "todo")

    def test_strikethrough_run(self):
        runs = markdown_view.inline_runs("~~gone~~ kept")
        self.assertEqual(runs[0], ("gone", ("strike",), None))
        self.assertEqual(runs[1], (" kept", (), None))

    def test_to_plain_flattens_markdown(self):
        text = markdown_view.to_plain("# Title\n\n- one **bold**\n\n| A | B |\n| --- | --- |\n| 1 | 2 |")
        self.assertIn("Title", text)
        self.assertIn("- one bold", text)
        self.assertIn("1 | 2", text)
        self.assertNotIn("**", text)

    def test_empty_text_has_no_blocks(self):
        self.assertEqual(markdown_view.parse_markdown(""), [])
        self.assertEqual(markdown_view.parse_markdown(None), [])


class RenderTests(unittest.TestCase):
    FONTS = {"sans": "Segoe UI", "serif": "Georgia", "mono": "Consolas", "size": 10}
    PALETTE = {
        "text_fg": "#f0eef8",
        "muted_fg": "#9a93b5",
        "gold": "#f2c35b",
        "fg": "#f0eef8",
        "code_bg": "#1b1628",
        "rule": "#2f2748",
    }

    class FakeText:
        def __init__(self):
            self.value = ""
            self.tags = {}
            self.state = ""
            self.scrolled = None

        def configure(self, **kwargs):
            if "state" in kwargs:
                self.state = kwargs["state"]

        def delete(self, *args):
            self.value = ""

        def insert(self, index, text, tags=()):
            self.value += text

        def tag_configure(self, name, **kwargs):
            self.tags.setdefault(name, {}).update(kwargs)

        def tag_bind(self, *args, **kwargs):
            pass

        def yview_moveto(self, value):
            self.scrolled = value

    def render(self, text, **kwargs):
        widget = self.FakeText()
        markdown_view.render(widget, text, self.PALETTE, self.FONTS, **kwargs)
        return widget

    def test_text_and_block_tags_are_written(self):
        widget = self.render("# Title\n\n- a **b**")
        self.assertIn("Title", widget.value)
        self.assertIn("\u2022", widget.value)
        self.assertIn("b", widget.value)
        self.assertEqual(widget.state, "disabled")
        self.assertIn("md_h1", widget.tags)
        self.assertIn("md_body", widget.tags)
        self.assertEqual(widget.scrolled, 0.0)

    def test_headings_use_the_serif_gold_style(self):
        widget = self.render("# Title")
        self.assertEqual(widget.tags["md_h1"]["foreground"], "#f2c35b")
        self.assertEqual(widget.tags["md_h1"]["font"][0], "Georgia")

    def test_placeholder_is_muted(self):
        widget = self.render("(no summary yet)", placeholder=True)
        self.assertEqual(widget.tags["md_body"]["foreground"], "#9a93b5")
        self.assertIn("no summary yet", widget.value)

    def test_links_get_their_own_clickable_tag(self):
        widget = self.render("see [docs](https://example.test)")
        self.assertTrue(any(name.startswith("md_link_") for name in widget.tags))
        self.assertIn("docs", widget.value)

    def test_task_markers_and_strikethrough(self):
        widget = self.render("- [x] shipped\n- [ ] pending\n\n~~old~~")
        self.assertIn("[x]", widget.value)
        self.assertIn("[ ]", widget.value)
        self.assertIn("shipped", widget.value)
        self.assertTrue(any(tag.get("overstrike") for tag in widget.tags.values()))

    def test_empty_text_falls_back_to_a_placeholder(self):
        widget = self.render("")
        self.assertEqual(widget.value, "(empty)")


if __name__ == "__main__":
    unittest.main()
