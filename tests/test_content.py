import unittest

import content

DETAIL = {
    "id": "rec-1",
    "transcript": {"text": "We agreed to renew the lease in March."},
    "summarizations": {
        "s1": {
            "updatedAt": "2026-03-01T10:00:00Z",
            "processingStatus": "completed",
            "v2": {
                "summary": {"markdown": "## Lease renewal\nDiscussed terms."},
                "mindMap": {
                    "nodes": [
                        {"label": "Lease", "children": [{"label": "March deadline"}]},
                        {"label": "Terms"},
                    ]
                },
            },
        }
    },
}


class ContentTests(unittest.TestCase):
    def test_summary_and_mindmap_render(self):
        self.assertIn("Lease renewal", content.summary_markdown(DETAIL))
        self.assertEqual(
            content.mindmap_text(DETAIL), "- Lease\n  - March deadline\n- Terms"
        )

    def test_latest_summarization_wins(self):
        detail = {
            "summarizations": {
                "old": {"updatedAt": "2026-01-01T00:00:00Z", "processingStatus": "completed",
                        "v2": {"summary": {"markdown": "old"}}},
                "new": {"updatedAt": "2026-05-01T00:00:00Z", "processingStatus": "completed",
                        "v2": {"summary": {"markdown": "new"}}},
            }
        }
        self.assertEqual(content.summary_markdown(detail), "new")

    def test_summary_status_when_not_completed(self):
        detail = {"summarizations": {"s": {"updatedAt": "2026-01-01", "processingStatus": "running"}}}
        self.assertEqual(content.summary_markdown(detail), "")
        self.assertIn("running", content.summary_display(detail))
        self.assertIn("not started", content.summary_display({}))

    def test_breakdown_is_appended_to_display_only(self):
        self.assertNotIn("AI Breakdown", content.summary_display(DETAIL))
        shown = content.summary_display(DETAIL, "Key points")
        self.assertIn("AI Breakdown", shown)
        self.assertIn("Key points", shown)
        # The raw summary used for export stays free of the breakdown.
        self.assertNotIn("Key points", content.summary_markdown(DETAIL))

    def test_processing_states_and_labels(self):
        running = {"summarizations": {"s": {"updatedAt": "2026-01-01", "processingStatus": "running"}}}
        done = {"summarizations": {"s": {"updatedAt": "2026-01-01", "processingStatus": "completed"}}}
        self.assertTrue(content.is_processing(running))
        self.assertFalse(content.is_processing(done))
        self.assertEqual(content.summary_status_label(done), "summary ready")
        self.assertEqual(content.summary_status_label(running), "summary processing")
        self.assertEqual(content.summary_status_label({}), "no summary yet")

    def test_notes_text(self):
        self.assertEqual(content.notes_text(["a", "b"], "body"), "Tags: a, b\n\nbody")
        self.assertEqual(content.notes_text([], "body"), "body")
        self.assertEqual(content.notes_text([], ""), "")

    def test_search_text_covers_summary_transcript_and_mindmap(self):
        text = content.search_text(DETAIL, "Quarterly review")
        for needle in ("quarterly review", "lease renewal", "renew the lease", "march deadline"):
            self.assertIn(needle, text)

    def test_sanitize_and_unique_path(self):
        self.assertEqual(content.sanitize_filename('a/b:c*?"<>|d'), "abcd")
        self.assertEqual(content.sanitize_filename("   "), "untitled")
        import os
        import tempfile

        folder = tempfile.mkdtemp()
        first = os.path.join(folder, "x.txt")
        open(first, "w").close()
        second = content.unique_path(first)
        self.assertTrue(second.endswith("x (2).txt"), second)

    def test_audio_candidates(self):
        self.assertEqual(content.find_audio_candidates(DETAIL), [])
        payload = {
            "id": "r",
            "media": {"audioUrl": "https://cdn.example.com/a/recording.m4a"},
            "transcript": {"text": "hi"},
        }
        found = content.find_audio_candidates(payload)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0][1], "https://cdn.example.com/a/recording.m4a")
        self.assertIn("audioUrl", found[0][0])


if __name__ == "__main__":
    unittest.main()
