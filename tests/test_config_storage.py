import json
import os
import sys
import unittest

import helpers

helpers.isolate()

import settings_store  # noqa: E402


class ConfigStorageTests(unittest.TestCase):
    def setUp(self):
        self.root = helpers.isolate()

    def test_secrets_round_trip(self):
        settings_store.save_config(
            {"pocket_api_key": "pk-secret", "sync_token": "sync-token-0123456789"}
        )
        cfg = settings_store.load_config()
        self.assertEqual(cfg["pocket_api_key"], "pk-secret")
        self.assertEqual(cfg["sync_token"], "sync-token-0123456789")

    def test_the_key_is_not_plaintext_in_the_file_on_windows(self):
        settings_store.save_config({"pocket_api_key": "pk-not-in-file"})
        raw = helpers.read_text(os.path.join(settings_store.config_dir(), "config.json"))
        if sys.platform == "win32":
            self.assertNotIn("pk-not-in-file", raw)
        self.assertEqual(settings_store.load_config()["pocket_api_key"], "pk-not-in-file")

    def test_plaintext_config_from_an_older_version_still_loads(self):
        os.makedirs(settings_store.config_dir(), exist_ok=True)
        path = os.path.join(settings_store.config_dir(), "config.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"pocket_api_key": "legacy-plain", "theme": "light"}, handle)
        cfg = settings_store.load_config()
        self.assertEqual(cfg["pocket_api_key"], "legacy-plain")
        self.assertEqual(cfg["theme"], "light")

    def test_data_saves_are_durable_in_sqlite(self):
        data = settings_store.load_data()
        settings_store.set_note(data, "r1", "first", [])
        settings_store.save_data(data)
        settings_store.set_note(data, "r1", "second", [])
        settings_store.save_data(data)

        self.assertEqual(settings_store.get_note(settings_store.load_data(), "r1")["note"], "second")
        # SQLite (WAL) is the store now; a whole-document JSON rewrite is gone.
        self.assertFalse(os.path.exists(os.path.join(settings_store.config_dir(), "data.json")))
        self.assertTrue(os.path.exists(os.path.join(settings_store.config_dir(), "library.sqlite3")))

    def test_a_corrupt_library_database_is_moved_aside_instead_of_blocking_startup(self):
        settings_store.config_dir()
        path = os.path.join(settings_store.config_dir(), "library.sqlite3")
        with open(path, "wb") as handle:
            handle.write(b"not a database" * 200)
        self.assertEqual(settings_store.load_data()["records"], {})
        damaged = [name for name in os.listdir(settings_store.config_dir()) if ".corrupt-" in name]
        self.assertTrue(damaged, "the damaged file must be kept, not deleted")

    def test_font_size_default_is_a_number(self):
        self.assertIsInstance(settings_store.load_config()["font_size"], int)


if __name__ == "__main__":
    unittest.main()
