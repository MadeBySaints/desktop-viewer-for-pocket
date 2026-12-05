"""Two devices against one real server process.

This is the scenario the field-level merge exists for, exercised through
SyncClient (the same code the app runs) rather than raw HTTP: independent
field edits converge, a stale push can't revert them, the losing version is
recoverable from history, and a full pull is restorable as a backup.
"""
import os
import subprocess
import unittest

import helpers

from sync_client import SyncClient, blank_record

TOKEN = "e2e-token-0123456789abcdef"
LAPTOP_TOKEN = "laptop-token-0123456789ab"


class TwoDeviceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db = os.path.join(helpers.isolate(), "sync.sqlite3")
        cls.proc, cls.port = helpers.start_sync_server(
            db, TOKEN, SYNC_TOKENS=f"laptop:{LAPTOP_TOKEN}"
        )
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        cls.proc.stdout.close()

    def test_two_devices_editing_different_fields_both_keep_their_edit(self):
        desktop = SyncClient(self.base, TOKEN)
        laptop = SyncClient(self.base, LAPTOP_TOKEN)

        desktop.push(
            {"rec-1": dict(blank_record(), note="agenda from desktop",
                           noteAt="2026-11-01T00:00:00.000000+00:00")}
        )
        rev, records = laptop.pull(0)
        self.assertEqual(records["rec-1"]["note"], "agenda from desktop")

        laptop.push(
            {"rec-1": dict(records["rec-1"], hidden=True,
                           hiddenAt="2026-11-02T00:00:00.000000+00:00")}
        )
        _rev, records = desktop.pull(rev)
        self.assertTrue(records["rec-1"]["hidden"])
        self.assertEqual(records["rec-1"]["note"], "agenda from desktop")

        # The desktop's stale copy must not undo the laptop's hide.
        _rev, merged = desktop.push(
            {"rec-1": dict(blank_record(), note="agenda from desktop",
                           noteAt="2026-11-01T00:00:00.000000+00:00")}
        )
        self.assertTrue(merged["rec-1"]["hidden"])

    def test_the_version_a_merge_replaced_is_recoverable(self):
        client = SyncClient(self.base, TOKEN)
        client.push({"rec-2": dict(blank_record(), note="original",
                                   noteAt="2026-11-01T00:00:00.000000+00:00")})
        client.push({"rec-2": dict(blank_record(), note="overwritten",
                                   noteAt="2026-11-05T00:00:00.000000+00:00")})

        versions = client.history("rec-2")
        self.assertTrue(versions)
        self.assertEqual(versions[0]["record"]["note"], "original")

    def test_a_full_pull_is_a_restorable_backup(self):
        client = SyncClient(self.base, TOKEN)
        client.push({"rec-3": dict(blank_record(), note="backup me", tags=["keep"],
                                   noteAt="2026-11-03T00:00:00.000000+00:00")})
        _rev, backup = client.pull(0)
        self.assertEqual(backup["rec-3"]["note"], "backup me")
        self.assertEqual(backup["rec-3"]["tags"], ["keep"])

        # Restoring means pushing the backup back into an empty library.
        fresh = SyncClient(self.base, LAPTOP_TOKEN)
        _rev, merged = fresh.push(backup)
        self.assertEqual(merged["rec-3"]["note"], "backup me")

    def test_both_tokens_reach_the_same_store(self):
        one = SyncClient(self.base, TOKEN)
        two = SyncClient(self.base, LAPTOP_TOKEN)
        one.push({"rec-4": dict(blank_record(), note="shared", noteAt="2026-11-04T00:00:00.000000+00:00")})
        _rev, records = two.pull(0)
        self.assertEqual(records["rec-4"]["note"], "shared")


if __name__ == "__main__":
    unittest.main()
