"""Shared native POSIX and Windows file locks."""

import os
from pathlib import Path

if os.name == "posix":
    import fcntl
    import threading
    import time

    class _PosixLock(threading.local):
        fd = None
        depth = 0

        def __init__(self, path, timeout):
            self.path = os.fspath(path)
            self.timeout = timeout

        @property
        def is_locked(self):
            return self.fd is not None and self.pid == os.getpid()

        def __enter__(self):
            if self.is_locked:
                self.depth += 1
                return self
            if self.fd is not None:  # Inherited across fork. Leave the parent's lock intact.
                os.close(self.fd)
                self.fd = None
            deadline = time.monotonic() + self.timeout
            while True:
                fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    # A different locker may have unlinked the inode while we waited.
                    if os.fstat(fd).st_nlink:
                        self.pid = os.getpid()
                        self.depth = 1
                        self.fd = fd
                        return self
                except BlockingIOError:
                    pass
                finally:
                    if self.fd is None:
                        os.close(fd)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    from filelock import Timeout

                    raise Timeout(self.path)
                time.sleep(min(remaining, 0.05))

        def __exit__(self, *exc):
            self.depth -= 1
            if not self.depth:
                fd, self.fd = self.fd, None
                try:
                    if self.pid == os.getpid():
                        fcntl.flock(fd, fcntl.LOCK_UN)
                finally:
                    os.close(fd)


def file_lock(path: Path, timeout_sec: float = 120):
    parent = path.parent
    if not parent.is_dir():
        parent.mkdir(parents=True, exist_ok=True)
    timeout = max(0, timeout_sec)
    if os.name == "posix":
        return _PosixLock(path, timeout)
    from filelock import FileLock

    return FileLock(path, timeout=timeout)
