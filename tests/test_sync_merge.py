import unittest

from sync_client import SyncClient, blank_record, merge_record, merge_records

T1 = "2026-11-01T10:00:00.000000+00:00"
T2 = "2026-11-02T10:00:00.000000+00:00"
T3 = "2026-11-03T10:00:00.000000+00:00"


def rec(**kwargs):
    base = blank_record()
    base.update(kwargs)
    return base


class MergeTests(unittest.TestCase):
    def test_blank_record_has_every_syncable_field(self):
        self.assertEqual(
            set(blank_record()), {"hidden", "hiddenAt", "note", "tags", "noteAt", "breakdown", "breakdownAt"}
        )

    def test_newest_note_wins(self):
        merged = merge_record(rec(note="old", noteAt=T1), rec(note="new", noteAt=T2))
        self.assertEqual(merged["note"], "new")

    def test_older_note_loses(self):
        merged = merge_record(rec(note="keep", noteAt=T3), rec(note="stale", noteAt=T1))
        self.assertEqual(merged["note"], "keep")

    def test_untimestamped_legacy_data_loses_to_a_real_edit(self):
        merged = merge_record(rec(note="legacy"), rec(note="edited", noteAt=T1))
        self.assertEqual(merged["note"], "edited")

    def test_deletion_beats_the_older_copy(self):
        merged = merge_record(rec(note="text", tags=["a"], noteAt=T1), rec(note="", tags=[], noteAt=T2))
        self.assertEqual(merged["note"], "")
        self.assertEqual(merged["tags"], [])

    def test_hidden_and_note_are_independent(self):
        # Device A hides it; device B (not yet caught up) edits only the note.
        a = rec(hidden=True, hiddenAt=T2, note="", noteAt=None)
        b = rec(hidden=False, hiddenAt=None, note="edited on B", noteAt=T3)
        merged = merge_record(a, b)
        self.assertTrue(merged["hidden"])
        self.assertEqual(merged["note"], "edited on B")

    def test_breakdown_merges_independently(self):
        merged = merge_record(rec(breakdown="old", breakdownAt=T1), rec(breakdown="new", breakdownAt=T2))
        self.assertEqual(merged["breakdown"], "new")
        # A note edit must not wipe the breakdown.
        merged = merge_record(
            rec(breakdown="kept", breakdownAt=T3), rec(note="note", noteAt=T2, breakdownAt=T1)
        )
        self.assertEqual(merged["breakdown"], "kept")
        self.assertEqual(merged["note"], "note")

    def test_garbage_input_is_normalised(self):
        merged = merge_record({"tags": "not-a-list", "note": 5, "breakdown": None}, {"hidden": "yes"})
        self.assertEqual(merged["tags"], [])
        self.assertEqual(merged["note"], "")
        self.assertEqual(merged["breakdown"], "")
        self.assertTrue(merged["hidden"])

    def test_merge_records_covers_both_sides(self):
        merged = merge_records(
            {"a": rec(note="local only"), "b": rec(note="local", noteAt=T1)},
            {"b": rec(note="remote", noteAt=T2), "c": rec(note="remote only")},
        )
        self.assertEqual(set(merged), {"a", "b", "c"})
        self.assertEqual(merged["a"]["note"], "local only")
        self.assertEqual(merged["b"]["note"], "remote")
        self.assertEqual(merged["c"]["note"], "remote only")

    def test_merge_records_ignores_junk_rows(self):
        merged = merge_records({"a": rec()}, {"": rec(), "b": "nope"})
        self.assertEqual(set(merged), {"a"})


class ClientConstructionTests(unittest.TestCase):
    def test_rejects_missing_or_scheme_less_urls(self):
        for bad in ("", "pocket-sync.example.com", "ftp://host", " file:///tmp/x"):
            with self.assertRaises(ValueError):
                SyncClient(bad, "token-0123456789abcdef")

    def test_rejects_missing_token(self):
        with self.assertRaises(ValueError):
            SyncClient("https://example.com", "")

    def test_strips_trailing_slash(self):
        self.assertEqual(SyncClient("https://example.com/", "token-0123456789abcdef").base_url,
                         "https://example.com")


if __name__ == "__main__":
    unittest.main()
