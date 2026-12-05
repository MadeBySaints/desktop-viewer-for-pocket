import unittest

import markdown_html


class HtmlTests(unittest.TestCase):
    def test_headings_paragraphs_and_emphasis(self):
        page = markdown_html.to_html("# Title\n\nHello **world** and *you*")
        self.assertIn("<h1>Title</h1>", page)
        self.assertIn("<strong>world</strong>", page)
        self.assertIn("<em>you</em>", page)

    def test_raw_html_in_the_summary_is_escaped(self):
        page = markdown_html.to_html("a <script>alert(1)</script> b")
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<script>", page)

    def test_link_href_is_escaped(self):
        page = markdown_html.to_html("[x](https://example.test/?a=1&b=2)")
        self.assertIn('href="https://example.test/?a=1&amp;b=2"', page)

    def test_code_block_is_escaped(self):
        page = markdown_html.to_html("```\nif a < b:\n    pass\n```")
        self.assertIn("<pre><code>if a &lt; b:", page)

    def test_task_list_renders_checkboxes(self):
        page = markdown_html.to_html("- [x] done\n- [ ] todo")
        self.assertIn('type="checkbox" disabled checked', page)
        self.assertIn('type="checkbox" disabled>', page)
        self.assertIn("done", page)
        self.assertIn("todo", page)

    def test_nested_list_closes_its_tags(self):
        page = markdown_html.to_html("- one\n  - two\n\n- three")
        self.assertEqual(page.count("<ul>"), page.count("</ul>"))
        self.assertIn("<li>three</li>", page)

    def test_table_marks_the_header_row(self):
        page = markdown_html.to_html("| A | B |\n| --- | --- |\n| 1 | 2 |")
        self.assertIn("<th>A</th>", page)
        self.assertIn("<td>2</td>", page)

    def test_rule_and_quote(self):
        page = markdown_html.to_html("---\n> quoted")
        self.assertIn("<hr>", page)
        self.assertIn("<blockquote>quoted</blockquote>", page)


if __name__ == "__main__":
    unittest.main()
