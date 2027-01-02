"""Non-blocking SessionStart warmup hook for frugal-llm-forge.

Exits in <100ms with no stdout/stderr so it never slows down or disrupts
Claude Code, Codex CLI, Antigravity, or Qwen Code session startup.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

COOLDOWN_SEC = 120.0
# Keep the probe well inside the <100ms exit contract even when the port
# is firewalled and the connect would otherwise hang until timeout.
PORT_PROBE_TIMEOUT_SEC = 0.05


def _port_open(host: str, port: int, timeout: float = PORT_PROBE_TIMEOUT_SEC) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _claim_spawn(stamp_file: Path) -> bool:
    """Atomically claim the right to spawn, honouring the cooldown.

    O_EXCL creation means simultaneous session starts cannot both spawn.
    A stamp older than the cooldown is stale and may be reclaimed once.
    """
    for _ in range(2):
        try:
            fd = os.open(stamp_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                age = time.time() - stamp_file.stat().st_mtime
            except OSError:
                return False
            if 0 <= age < COOLDOWN_SEC:
                return False
            # Reclaim by renaming, not unlinking: only one racer can move
            # the stale stamp, so nobody can delete a fresh stamp another
            # session just created and then spawn alongside it.
            trash = stamp_file.with_name(f"{stamp_file.name}.stale-{os.getpid()}")
            try:
                os.rename(stamp_file, trash)
            except OSError:
                return False
            trash.unlink(missing_ok=True)
            continue
        with os.fdopen(fd, "w", encoding="ascii") as stamp:
            stamp.write(str(time.time()))
        return True
    return False


def _spawn_detached(cmd: list[str]) -> None:
    if os.name == "nt":
        base_flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        breakaway = 0x01000000  # CREATE_BREAKAWAY_FROM_JOB
        try:
            subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=base_flags | breakaway,
            )
            return
        except OSError:
            subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=base_flags,
            )
    else:
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )


def main() -> int:
    # Everything that can fail (env parsing, home lookup, file and socket
    # I/O) runs inside this guard: a malformed FRUGAL_LLM_PORT or a
    # missing home directory must still exit silently with code 0.
    try:
        host = os.environ.get("FRUGAL_LLM_HOST", "127.0.0.1")
        port = int(os.environ.get("FRUGAL_LLM_PORT", "8080"))
        flf_bin = Path.home() / ".local" / "bin" / ("flf.exe" if os.name == "nt" else "flf")
        stamp_file = Path(tempfile.gettempdir()) / f"frugal-warmup-{port}.stamp"
        if not flf_bin.is_file() or _port_open(host, port):
            return 0
        if not _claim_spawn(stamp_file):
            return 0
        try:
            _spawn_detached([str(flf_bin), "serve", "start"])
        except OSError:
            # A failed spawn must not block retries for the whole cooldown.
            stamp_file.unlink(missing_ok=True)
            return 0
    except (OSError, RuntimeError, ValueError):
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
