import os
import unittest

import helpers

helpers.isolate()

import detail_cache  # noqa: E402

DETAIL = {
    "id": "rec-1",
    "transcript": {"text": "We agreed to renew the lease in March."},
    "summarizations": {
        "s": {
            "updatedAt": "2026-01-01T00:00:00Z",
            "processingStatus": "completed",
            "v2": {"summary": {"markdown": "Lease renewal discussed"},
                   "mindMap": {"nodes": [{"label": "deadline"}]}},
        }
    },
}


class DetailCacheTests(unittest.TestCase):
    def setUp(self):
        self.cache = detail_cache.DetailCache(os.path.join(helpers.isolate(), "cache.sqlite3"))

    def tearDown(self):
        self.cache.close()

    def test_save_and_load_roundtrip(self):
        self.assertIsNone(self.cache.load("missing"))
        self.cache.save("rec-1", DETAIL, "Lease call")
        self.assertEqual(self.cache.load("rec-1"), DETAIL)
        self.assertEqual(len(self.cache.ids()), 1)

    def test_save_overwrites(self):
        self.cache.save("rec-1", DETAIL, "first")
        changed = dict(DETAIL, transcript={"text": "different"})
        self.cache.save("rec-1", changed, "second")
        self.assertEqual(self.cache.load("rec-1")["transcript"]["text"], "different")
        self.assertEqual(len(self.cache.ids()), 1)

    def test_rejects_empty_payloads(self):
        self.cache.save("rec-1", {}, "x")
        self.cache.save("", DETAIL, "x")
        self.assertEqual(self.cache.ids(), set())

    def test_search_matches_transcript_and_summary(self):
        self.cache.save("rec-1", DETAIL, "Lease call")
        self.assertEqual(self.cache.search("renew the lease"), {"rec-1"})
        self.assertEqual(self.cache.search("LEASE RENEWAL"), {"rec-1"})
        self.assertEqual(self.cache.search("nothing here"), set())

    def test_search_requires_two_characters(self):
        self.cache.save("rec-1", DETAIL, "Lease call")
        self.assertEqual(self.cache.search("x"), set())

    def test_search_treats_wildcards_literally(self):
        self.cache.save("rec-1", DETAIL, "Lease call")
        self.assertEqual(self.cache.search("%"), set())
        self.assertEqual(self.cache.search("_"), set())

    def test_prune_removes_recordings_no_longer_present(self):
        self.cache.save("keep", DETAIL, "")
        self.cache.save("drop", DETAIL, "")
        self.assertEqual(self.cache.prune(["keep"]), 1)
        self.assertEqual(self.cache.ids(), {"keep"})

    def test_clear(self):
        self.cache.save("a", DETAIL, "")
        self.assertEqual(self.cache.clear(), 1)
        self.assertEqual(self.cache.ids(), set())

    def test_corrupt_row_loads_as_none(self):
        self.cache.save("rec-1", DETAIL, "")
        with self.cache._lock:
            self.cache._db.execute("UPDATE details SET payload = ? WHERE recording_id = ?", ("{oops", "rec-1"))
            self.cache._db.commit()
        self.assertIsNone(self.cache.load("rec-1"))


if __name__ == "__main__":
    unittest.main()
