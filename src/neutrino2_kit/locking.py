"""Shared native POSIX and Windows file locks."""

from pathlib import Path

from filelock import FileLock


def file_lock(path: Path, timeout_sec: float = 120) -> FileLock:
    parent = path.parent
    if not parent.is_dir():
        parent.mkdir(parents=True, exist_ok=True)
    return FileLock(path, timeout=max(0, timeout_sec))
