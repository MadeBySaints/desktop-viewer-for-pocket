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

    def test_migrates_version_1_file(self):
        os.makedirs(os.path.dirname(self.data_path), exist_ok=True)
        with open(self.data_path, "w", encoding="utf-8") as handle:
            json.dump({"hidden": ["h1"], "notes": {"n1": {"note": "legacy", "tags": ["t"]}}}, handle)
        data = settings_store.load_data()
        self.assertTrue(settings_store.is_hidden(data, "h1"))
        self.assertEqual(settings_store.get_note(data, "n1"), {"note": "legacy", "tags": ["t"]})
        settings_store.save_data(data)
        with open(self.data_path, encoding="utf-8") as handle:
            on_disk = json.load(handle)
        self.assertNotIn("hidden", on_disk)
        self.assertNotIn("notes", on_disk)

    def test_corrupt_file_falls_back_to_empty(self):
        os.makedirs(os.path.dirname(self.data_path), exist_ok=True)
        with open(self.data_path, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        self.assertEqual(settings_store.load_data()["records"], {})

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

    def test_config_holds_sync_settings_but_no_records(self):
        config = settings_store.load_config()
        self.assertEqual(config["sync_url"], "")
        self.assertEqual(config["sync_token"], "")
        self.assertNotIn("records", config)


if __name__ == "__main__":
    unittest.main()
