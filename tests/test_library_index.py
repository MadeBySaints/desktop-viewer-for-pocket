import os
import unittest

import helpers

helpers.isolate()

import library_index  # noqa: E402


DETAIL = {
    "transcript": {
        "text": (
            "We renewed the lease on the warehouse. The rent goes up by four percent next "
            "March, and Dana will send the signed copy to legal.\n\n"
            "Separately, the hiring panel wants two more engineers before the summer."
        )
    },
    "summarizations": {
        "s1": {
            "updatedAt": "2026-02-01T10:00:00Z",
            "processingStatus": "completed",
            "v2": {
                "summary": {"markdown": "**Key Points**\n- Lease renewed\n- Rent +4% in March"},
                "mindMap": {"nodes": [{"label": "Lease", "children": [{"label": "Warehouse"}]}]},
            },
        }
    },
}


class ChunkingTests(unittest.TestCase):
    def test_short_text_is_one_chunk(self):
        self.assertEqual(library_index.split_chunks("One sentence."), ["One sentence."])

    def test_long_text_is_split_within_the_limit(self):
        text = " ".join(f"Sentence number {n} talks about the budget." for n in range(200))
        chunks = library_index.split_chunks(text, limit=400, overlap=60)
        self.assertGreater(len(chunks), 3)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 400)

    def test_passages_overlap_so_boundary_facts_stay_findable(self):
        text = " ".join(f"Point {n} is about the warehouse lease." for n in range(60))
        chunks = library_index.split_chunks(text, limit=300, overlap=80)
        self.assertTrue(any(chunks[i][-25:] in chunks[i + 1] for i in range(len(chunks) - 1)))

    def test_unpunctuated_text_still_chunks(self):
        chunks = library_index.split_chunks("x" * 2500, limit=500, overlap=0)
        self.assertEqual([len(chunk) for chunk in chunks], [500] * 5)


class MatchTests(unittest.TestCase):
    def test_stopwords_are_dropped_and_terms_become_prefixes(self):
        self.assertEqual(library_index.build_match("what did we decide about the budget"), "decide* OR budget*")

    def test_operators_cannot_be_injected(self):
        self.assertEqual(library_index.build_match('budget" OR (delete*)'), "budget* OR delete*")

    def test_empty_query_has_no_match(self):
        self.assertIsNone(library_index.build_match("   "))
        self.assertIsNone(library_index.build_match("the of and"))


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(helpers.isolate(), "index.sqlite3")
        self.index = library_index.LibraryIndex(self.path)

    def test_indexes_every_source_and_finds_a_transcript_phrase(self):
        stored = self.index.index_recording("r1", DETAIL, "Lease call", "2026-02-01")
        self.assertGreaterEqual(stored, 3)
        hits = self.index.search("warehouse lease")
        self.assertTrue(hits)
        self.assertEqual({hit["recording_id"] for hit in hits}, {"r1"})
        self.assertTrue(any("renewed" in hit["text"].lower() for hit in hits))

    def test_notes_are_searchable_and_carry_the_title(self):
        self.index.index_recording("r1", DETAIL, "Lease call", "2026-02-01", note="ask Dana about the boiler")
        hits = self.index.search("boiler")
        self.assertEqual(len(hits), 1)
        self.assertIn("Lease call", hits[0]["heading"])

    def test_ranking_prefers_the_recording_that_actually_mentions_the_topic(self):
        self.index.index_recording("lease", DETAIL, "Lease call", "2026-02-01")
        self.index.index_recording(
            "hiring",
            {
                "transcript": {
                    "text": "The hiring panel met. We discussed the warehouse lease only briefly, "
                    "but the main topic was two more engineers and the interview loop."
                }
            },
            "Hiring sync",
            "2026-02-02",
        )
        hits = self.index.search("hiring panel engineers")
        self.assertEqual(hits[0]["recording_id"], "hiring")

    def test_reindexing_a_recording_replaces_its_passages(self):
        self.index.index_recording("r1", DETAIL)
        self.index.index_recording("r1", DETAIL)
        hits = self.index.search("warehouse")
        self.assertEqual({hit["recording_id"] for hit in hits}, {"r1"})
        self.assertEqual(self.index.count()[1], 1)

    def test_an_unchanged_recording_is_not_rechunked(self):
        self.assertGreater(
            self.index.index_recording("r1", DETAIL, "Lease call", "2026-02-01"), 0
        )
        self.assertEqual(
            self.index.index_recording("r1", DETAIL, "Lease call", "2026-02-01"), 0,
            "a matching fingerprint should skip chunking and FTS writes",
        )

    def test_a_changed_note_or_title_reindexes(self):
        self.index.index_recording("r1", DETAIL, "Lease call", "2026-02-01", note="ask about the boiler")
        self.assertGreater(
            self.index.index_recording("r1", DETAIL, "Lease call", "2026-02-01", note="ask about the furnace"),
            0,
        )
        self.assertEqual([hit["recording_id"] for hit in self.index.search("furnace")], ["r1"])
        self.assertEqual(self.index.search("boiler"), [])

    def test_a_pruned_recording_indexes_again_if_it_comes_back(self):
        self.index.index_recording("r1", DETAIL, "Lease call", "2026-02-01")
        self.index.prune([])
        self.assertGreater(
            self.index.index_recording("r1", DETAIL, "Lease call", "2026-02-01"), 0
        )

    def test_prune_drops_recordings_that_left_pocket(self):
        self.index.index_recording("r1", DETAIL)
        self.index.index_recording("r2", DETAIL)
        self.assertEqual(self.index.prune(["r1"]), 1)
        self.assertEqual({hit["recording_id"] for hit in self.index.search("warehouse")}, {"r1"})

    def test_snippet_is_a_window_around_the_term(self):
        self.index.index_recording("r1", DETAIL, "Lease call", "2026-02-01")
        hits = self.index.search("warehouse")
        self.assertTrue(hits)
        self.assertIn("warehouse", hits[0]["snippet"].lower())

    def test_search_still_works_without_fts5(self):
        self.index.index_recording("r1", DETAIL)
        self.index._fts = False
        hits = self.index.search("warehouse")
        self.assertEqual(hits[0]["recording_id"], "r1")


if __name__ == "__main__":
    unittest.main()
