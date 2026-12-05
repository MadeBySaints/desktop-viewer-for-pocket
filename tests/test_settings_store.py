import json
import os
import unittest

import helpers
import settings_store


class SettingsStoreTests(unittest.TestCase):
    def setUp(self):
        self.root = helpers.isolate()
        self.data_path = os.path.join(settings_store.config_dir(), "data.json")

    def test_defaults_and_roundtrip(self):
        data = settings_store.load_data()
        self.assertEqual(data["version"], 2)
        self.assertEqual(data["records"], {})
        settings_store.set_note(data, "r1", "hello", ["a"])
        settings_store.save_data(data)
        reloaded = settings_store.load_data()
        self.assertEqual(settings_store.get_note(reloaded, "r1"), {"note": "hello", "tags": ["a"]})

    def test_migrates_version_1_file_into_sqlite(self):
        os.makedirs(os.path.dirname(self.data_path), exist_ok=True)
        with open(self.data_path, "w", encoding="utf-8") as handle:
            json.dump(
                {"hidden": ["h1"], "notes": {"n1": {"note": "legacy", "tags": ["t"]}}, "lastSyncRev": 4},
                handle,
            )
        data = settings_store.load_data()
        self.assertTrue(settings_store.is_hidden(data, "h1"))
        self.assertEqual(settings_store.get_note(data, "n1"), {"note": "legacy", "tags": ["t"]})
        self.assertEqual(data["lastSyncRev"], 4)
        settings_store.save_data(data)
        # The JSON document is imported once and kept aside, not rewritten.
        self.assertFalse(os.path.exists(self.data_path))
        self.assertTrue(os.path.exists(self.data_path + ".migrated"))
        self.assertEqual(settings_store.get_note(settings_store.load_data(), "n1")["note"], "legacy")

    def test_corrupt_file_falls_back_to_empty(self):
        os.makedirs(os.path.dirname(self.data_path), exist_ok=True)
        with open(self.data_path, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        self.assertEqual(settings_store.load_data()["records"], {})
        # A corrupt legacy file is moved aside so it cannot be retried forever.
        self.assertTrue(os.path.exists(self.data_path + ".corrupt"))

    def test_writes_are_timestamped_for_sync(self):
        data = settings_store.load_data()
        settings_store.set_note(data, "r1", "n", [])
        settings_store.set_hidden(data, "r1", True)
        settings_store.set_breakdown(data, "r1", "breakdown")
        record = data["records"]["r1"]
        self.assertTrue(record["noteAt"] and record["hiddenAt"] and record["breakdownAt"])
        self.assertEqual(settings_store.get_breakdown(data, "r1"), "breakdown")

    def test_clearing_a_note_keeps_a_timestamped_record(self):
        data = settings_store.load_data()
        settings_store.set_note(data, "r1", "text", ["tag"])
        settings_store.set_note(data, "r1", "", [])
        record = data["records"]["r1"]
        self.assertEqual(record["note"], "")
        self.assertTrue(record["noteAt"])  # deletion must still win on merge

    def test_tag_inventory_and_rename(self):
        data = settings_store.load_data()
        settings_store.set_note(data, "r1", "a", ["legal", "home"])
        settings_store.set_note(data, "r2", "b", ["Legal"])
        settings_store.set_note(data, "r3", "c", ["home"])
        self.assertEqual(settings_store.all_tags(data)["home"], 2)

        changed = settings_store.rename_tag(data, "Legal", "legal")
        self.assertEqual(changed, 1)
        self.assertEqual(settings_store.get_note(data, "r2")["tags"], ["legal"])

        changed = settings_store.rename_tag(data, "legal", "")
        self.assertEqual(changed, 2)
        self.assertEqual(settings_store.get_note(data, "r1")["tags"], ["home"])

    def test_rename_dedupes_without_reordering(self):
        data = settings_store.load_data()
        settings_store.set_note(data, "r1", "", ["x", "y"])
        settings_store.rename_tag(data, "y", "x")
        self.assertEqual(settings_store.get_note(data, "r1")["tags"], ["x"])

    def test_a_data_json_written_by_the_old_build_is_merged_not_ignored(self):
        data = settings_store.load_data()
        settings_store.set_note(data, "r1", "written in the new build", [])
        settings_store.save_data(data)
        # The released build writes records with no per-field timestamps.
        with open(self.data_path, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "version": 2,
                    "records": {
                        "r1": {"note": "typed in the old build", "tags": []},
                        "r2": {"note": "only in the old build", "tags": []},
                    },
                    "lastSyncRev": 3,
                },
                handle,
            )
        merged = settings_store.load_data()
        self.assertEqual(
            settings_store.get_note(merged, "r1")["note"],
            "written in the new build",
            "an untimestamped legacy note must not erase a newer local one",
        )
        self.assertEqual(settings_store.get_note(merged, "r2")["note"], "only in the old build")
        self.assertEqual(merged["lastSyncRev"], 3)
        self.assertFalse(os.path.exists(self.data_path))

    def test_a_newer_legacy_note_still_wins(self):
        data = settings_store.load_data()
        settings_store.set_note(data, "r1", "local", [])
        settings_store.save_data(data)
        with open(self.data_path, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "version": 2,
                    "records": {
                        "r1": {
                            "note": "newer",
                            "tags": [],
                            "noteAt": "2999-01-01T00:00:00.000000+00:00",
                        }
                    },
                },
                handle,
            )
        self.assertEqual(settings_store.get_note(settings_store.load_data(), "r1")["note"], "newer")

    def test_a_save_round_trips_through_sqlite(self):
        data = settings_store.load_data()
        settings_store.set_note(data, "r1", "kept", ["tag"])
        settings_store.save_data(data)
        reloaded = settings_store.load_data()
        self.assertEqual(reloaded["records"]["r1"]["tags"], ["tag"])
        self.assertFalse(os.path.exists(self.data_path), "data.json must not be written any more")
        self.assertTrue(os.path.exists(os.path.join(settings_store.config_dir(), "library.sqlite3")))

    def test_config_holds_sync_settings_but_no_records(self):
        config = settings_store.load_config()
        self.assertEqual(config["sync_url"], "")
        self.assertEqual(config["sync_token"], "")
        self.assertNotIn("records", config)


if __name__ == "__main__":
    unittest.main()
