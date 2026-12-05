import sys
import unittest

import secretbox


class SecretboxTests(unittest.TestCase):
    def test_round_trip(self):
        stored = secretbox.protect("pk-live-abc123")
        self.assertEqual(secretbox.unprotect(stored), "pk-live-abc123")

    def test_windows_stores_ciphertext_not_the_key(self):
        stored = secretbox.protect("hunter2-very-secret")
        if sys.platform == "win32":
            self.assertTrue(secretbox.is_protected(stored))
            self.assertNotIn("hunter2", stored)
        else:
            # No stdlib DPAPI elsewhere: the value passes through unchanged.
            self.assertEqual(stored, "hunter2-very-secret")

    def test_protect_is_idempotent(self):
        once = secretbox.protect("abc")
        self.assertEqual(secretbox.protect(once), once)

    def test_plaintext_and_empty_values_pass_through(self):
        self.assertEqual(secretbox.unprotect("plain-value"), "plain-value")
        self.assertEqual(secretbox.protect(""), "")
        self.assertEqual(secretbox.unprotect(""), "")

    def test_damaged_ciphertext_does_not_raise(self):
        for damaged in ("dpapi:", "dpapi:not-base64!!", "dpapi:AAAA"):
            self.assertIsInstance(secretbox.unprotect(damaged), str)


if __name__ == "__main__":
    unittest.main()
