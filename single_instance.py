"""One writer per user.

Two copies of the app pointed at the same data.json are a genuine data-loss
risk: each keeps its own in-memory copy, each rewrites the whole file on save,
and whichever saves last silently drops the other's edits. A per-user lock file
makes the second launch say so instead.

The lock is an OS file lock, so it disappears when the process dies rather than
leaving a stale file that blocks every future launch.
"""
import os
import sys


class InstanceLock:
    """Advisory lock on a file. `acquire()` returns False if another process
    (or another open handle in this one) already holds it."""

    def __init__(self, path):
        self.path = path
        self._handle = None

    def acquire(self):
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        try:
            handle = open(self.path, "a+", encoding="utf-8")
        except OSError:
            return False
        try:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, ImportError):
            handle.close()
            return False
        self._handle = handle
        try:
            handle.seek(0)
            handle.truncate()
            handle.write(str(os.getpid()))
            handle.flush()
        except OSError:
            pass
        return True

    def release(self):
        if self._handle is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt

                self._handle.seek(0)
                msvcrt.locking(self._handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        except (OSError, ImportError):
            pass
        try:
            self._handle.close()
        finally:
            self._handle = None
