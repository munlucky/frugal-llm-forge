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

HOST = os.environ.get("FRUGAL_LLM_HOST", "127.0.0.1")
PORT = int(os.environ.get("FRUGAL_LLM_PORT", "8080"))
FLF_BIN = Path.home() / ".local" / "bin" / ("flf.exe" if os.name == "nt" else "flf")
STAMP_FILE = Path(tempfile.gettempdir()) / f"frugal-warmup-{PORT}.stamp"
COOLDOWN_SEC = 120.0


def _port_open(host: str, port: int, timeout: float = 0.15) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _recent_spawn() -> bool:
    try:
        age = time.time() - STAMP_FILE.stat().st_mtime
        return 0 <= age < COOLDOWN_SEC
    except OSError:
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
    try:
        if not FLF_BIN.is_file():
            return 0
        if _port_open(HOST, PORT) or _recent_spawn():
            return 0
        STAMP_FILE.write_text(str(time.time()), encoding="ascii")
        _spawn_detached([str(FLF_BIN), "serve", "start"])
    except (OSError, ValueError):
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
