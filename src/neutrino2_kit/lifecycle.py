"""On-demand Fermion lifecycle. Only the direct parent may stop a server."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from .lazy import Lazy, gettempdir, which
from .locking import file_lock

http, shutil, subprocess, urllib = map(Lazy, ("http", "shutil", "subprocess", "urllib"))

HOST = os.environ.get("NEUTRINO2_HOST", "127.0.0.1")
PORT = int(os.environ.get("NEUTRINO2_PORT", "8000"))
HEALTH_URL = f"http://{HOST}:{PORT}/health"
FERMION_BIN = os.path.expanduser(
    os.environ.get("FERMION_BIN") or which("fermion") or "~/.local/bin/fermion"
)
LOG_PATH = Path.home() / ".fermion/logs/neutrino2-serve.log"
STATE = Path(gettempdir()) / f"neutrino2-{PORT}"
if os.name == "posix":
    STATE = STATE.with_name(f"{STATE.name}-{os.getuid()}")
START_LOCK_FILE = STATE / "start.lock"
OWNER = STATE / "owner"
LAST_USED_FILE = STATE / "last_used"
IDLE_STOP_SEC = int(os.environ.get("NEUTRINO2_IDLE_STOP_SEC", "0"))


def touch_activity() -> None:
    try:
        try:
            if IDLE_STOP_SEC == 0 and 0 <= time.time() - LAST_USED_FILE.stat().st_mtime < 1:
                return
            os.utime(LAST_USED_FILE, None)
        except FileNotFoundError:
            STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
            LAST_USED_FILE.touch()
    except OSError:
        pass


def get_health(timeout: float = 1.5) -> dict | None:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=timeout) as response:
            if response.status == 200:
                data = json.load(response)
                if (
                    isinstance(data, dict)
                    and data.get("status") == "ok"
                    and data.get("model") == "neutrino-2"
                ):
                    return data
    except (OSError, ValueError, http.client.HTTPException):
        pass
    return None


def fermion_entry() -> list[str]:
    """Return the command for Fermion, through pinned_serve if its interpreter is known."""
    try:
        with open(FERMION_BIN, "rb") as script:
            first = script.readline(4096)
    except OSError:
        return [FERMION_BIN]
    python = os.fsdecode(first[2:].strip()) if first.startswith(b"#!") else ""
    # Only a plain interpreter path. An env or sh wrapper says nothing about the environment.
    if os.path.basename(python).startswith("python") and os.path.isabs(python) and os.access(python, os.X_OK):
        return [python, str(Path(__file__).with_name("pinned_serve.py"))]
    return [FERMION_BIN]


def serve_command() -> list[str]:
    return [
        *fermion_entry(),
        "serve",
        "neutrino-2",
        "--host",
        HOST,
        "--port",
        str(PORT),
        "--ctx",
        "131k",
        "--kv",
        "auto",
        "--effort",
        "low",
        "--temperature",
        "0",
        "--max-new-ceiling",
        "16384",
    ]


def _idle() -> bool:
    return IDLE_STOP_SEC > 0 and time.time() - LAST_USED_FILE.stat().st_mtime >= max(5, IDLE_STOP_SEC)


def _should_stop(pid: int) -> bool:
    try:
        if not _idle():
            return False
        health = get_health(timeout=2)
        if not health or health.get("pid") != pid:
            return False
        queue = health.get("queue")
        if not isinstance(queue, dict) or queue.get("running") != 0 or queue.get("waiting") != 0:
            touch_activity()
            return False
        return _idle()
    except (OSError, TypeError, ValueError):
        return False


def run_watchdog(token: str) -> int:
    # Keep the OS child handle even with idle shutdown disabled. A stale
    # state file or an unrelated PID returned by /health cannot be signalled.
    with (
        file_lock(STATE / "server.lock", 0),
        subprocess.Popen(serve_command(), stdin=subprocess.DEVNULL) as server,
    ):
        try:
            OWNER.write_text(token, encoding="ascii")
            while server.poll() is None:
                if OWNER.read_text(encoding="ascii") == "stop:" + token or _should_stop(server.pid):
                    break
                time.sleep(1)
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    server.kill()
            OWNER.unlink(missing_ok=True)
        return server.wait()


def ensure_running(startup_timeout: float = 45.0) -> dict:
    touch_activity()
    if health := get_health(timeout=1):
        return health
    with file_lock(START_LOCK_FILE):
        if health := get_health(timeout=1):
            touch_activity()
            return health
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        options = (
            {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS}
            if os.name == "nt"
            else {"start_new_session": True}
        )
        with LOG_PATH.open("a", encoding="utf-8") as log:
            from uuid import uuid4

            proc = subprocess.Popen(
                [sys.executable, "-m", "neutrino2_kit.lifecycle", "--watchdog", uuid4().hex],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                **options,
            )
        deadline = time.monotonic() + startup_timeout
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"fermion serve exited early (code={proc.returncode}); check {LOG_PATH}")
            if health := get_health():
                touch_activity()
                return health
            time.sleep(0.25)
        raise TimeoutError(f"Timed out waiting {startup_timeout:.0f}s for Neutrino-2 at {HEALTH_URL}")


def stop_server() -> bool:
    if not OWNER.is_file():
        return False
    with file_lock(START_LOCK_FILE):
        try:
            token = OWNER.read_text(encoding="ascii")
        except FileNotFoundError:
            return False
        if not token.startswith("stop:"):
            OWNER.write_text("stop:" + token, encoding="ascii")
        for _ in range(50):
            if not OWNER.exists():
                return True
            time.sleep(0.2)
        return False


if __name__ == "__main__" and sys.argv[1:2] == ["--watchdog"]:
    raise SystemExit(run_watchdog(sys.argv[2]))
