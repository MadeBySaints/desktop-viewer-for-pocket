import os
import tempfile
import unittest

import single_instance


class InstanceLockTests(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(prefix="dvtp-lock-"), "app.lock")

    def test_second_acquire_fails_until_the_first_releases(self):
        first = single_instance.InstanceLock(self.path)
        second = single_instance.InstanceLock(self.path)
        self.assertTrue(first.acquire())
        try:
            self.assertFalse(second.acquire())
        finally:
            first.release()
        self.assertTrue(second.acquire())
        second.release()

    def test_release_is_safe_to_call_twice(self):
        lock = single_instance.InstanceLock(self.path)
        self.assertTrue(lock.acquire())
        lock.release()
        lock.release()

    def test_lock_file_is_created_beside_the_app_data(self):
        lock = single_instance.InstanceLock(os.path.join(self.path, "nested", "app.lock"))
        self.assertTrue(lock.acquire())
        lock.release()
        self.assertTrue(os.path.exists(os.path.join(self.path, "nested", "app.lock")))


if __name__ == "__main__":
    unittest.main()
