"""On-demand server lifecycle. Only the direct parent may stop a server."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from .backends import get_backend
from .lazy import Lazy, gettempdir
from .locking import file_lock
from .profiles import selected

http, subprocess, urllib = map(Lazy, ("http", "subprocess", "urllib"))

PROFILE = selected()
BACKEND = get_backend(os.getenv("FRUGAL_LLM_BACKEND") or PROFILE.get("backend", "fermion"))
if PROFILE and PROFILE["backend"] != BACKEND.name:
    raise ValueError("FRUGAL_LLM_BACKEND conflicts with FRUGAL_LLM_PROFILE")
config = PROFILE.get("lifecycle", {})
inference = PROFILE.get("inference", {})
health_config = PROFILE.get("health", {})
HOST = os.getenv("FRUGAL_LLM_HOST", config.get("host", "127.0.0.1"))
PORT = int(os.getenv("FRUGAL_LLM_PORT", config.get("port", BACKEND.default_port)))
origin = f"http://{HOST}:{PORT}"
override = any(os.getenv("FRUGAL_LLM_" + key) for key in ("HOST", "PORT", "BASE_URL"))
BASE_URL = (
    os.getenv("FRUGAL_LLM_BASE_URL") or (None if override else inference.get("baseUrl")) or origin + "/v1"
).rstrip("/")
MODEL = os.getenv("FRUGAL_LLM_MODEL") or inference.get(
    "model", "neutrino-2" if BACKEND.name == "fermion" else "local"
)
default_health = (
    BASE_URL + "/models" if BACKEND.name == "openai_compat" else BASE_URL.removesuffix("/v1") + "/health"
)
HEALTH_URL = (
    os.getenv("FRUGAL_LLM_HEALTH_URL") or (None if override else health_config.get("url")) or default_health
)
MANAGED = (
    BACKEND.binary_env is not None
    and config.get("mode") != "external"
    and HOST in ("127.0.0.1", "localhost")
    and BASE_URL in (f"http://127.0.0.1:{PORT}/v1", f"http://localhost:{PORT}/v1")
)
FERMION_BIN = BACKEND.executable() if BACKEND.name == "fermion" else None
LOG_PATH = Path.home() / ".frugal/logs" / f"{BACKEND.name}-{PORT}.log"
STATE = Path(gettempdir()) / f"frugal-{BACKEND.name}-{PORT}"
if os.name == "posix":
    STATE = STATE.with_name(f"{STATE.name}-{os.getuid()}")
START_LOCK_FILE = STATE / "start.lock"
OWNER = STATE / "owner"
LAST_USED_FILE = STATE / "last_used"
IDLE_STOP_SEC = int(os.environ.get("FRUGAL_LLM_IDLE_STOP_SEC", "0"))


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
        request = HEALTH_URL
        if (key := os.getenv("FRUGAL_LLM_API_KEY")) and same_origin():
            request = urllib.request.Request(HEALTH_URL, headers={"Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if response.status == 200:
                return BACKEND.parse_health(json.load(response))
    except (OSError, ValueError, http.client.HTTPException):
        pass
    return None


def same_origin():
    from urllib.parse import urlsplit

    return urlsplit(BASE_URL)[:2] == urlsplit(HEALTH_URL)[:2]


def fermion_entry():
    from .backends.fermion import fermion_entry

    return fermion_entry(FERMION_BIN)


def serve_command():
    if not MANAGED:
        raise ValueError("External profile has no local command")
    return BACKEND.build_serve_command(PROFILE, HOST, PORT)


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


def no_window_options() -> dict:
    """Popen options that keep a console child from flashing a window on Windows.

    The flag constants only exist on Windows builds of subprocess, so fall
    back to their documented values; that also lets tests simulate Windows
    on any platform.
    """
    if os.name != "nt":
        return {}
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}


def run_watchdog(token: str) -> int:
    # Keep the OS child handle even with idle shutdown disabled. A stale
    # state file or an unrelated PID returned by /health cannot be signalled.
    server_options = no_window_options()
    with (
        file_lock(STATE / "server.lock", 0),
        subprocess.Popen(serve_command(), stdin=subprocess.DEVNULL, **server_options) as server,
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


def ensure_running(startup_timeout: float = health_config.get("startupTimeoutMs", 45000) / 1000) -> dict:
    touch_activity()
    if health := get_health(timeout=1):
        return health
    if not MANAGED:
        raise RuntimeError(f"External backend unavailable at {HEALTH_URL}")
    serve_command()  # Validate model settings before spawning the watchdog.
    with file_lock(START_LOCK_FILE):
        if health := get_health(timeout=1):
            touch_activity()
            return health
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        # CREATE_NO_WINDOW gives the watchdog its own hidden console, so it
        # is not attached to the launching terminal and closing that
        # terminal does not take the watchdog (or its server child) down.
        # CREATE_NEW_PROCESS_GROUP keeps Ctrl+C in the terminal from
        # reaching it. DETACHED_PROCESS must not be combined with
        # CREATE_NO_WINDOW; a detached console child creates a visible
        # console window of its own.
        options = (
            {
                "creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
                | no_window_options()["creationflags"]
            }
            if os.name == "nt"
            else {"start_new_session": True}
        )
        with LOG_PATH.open("a", encoding="utf-8") as log:
            from uuid import uuid4

            proc = subprocess.Popen(
                [sys.executable, "-m", "frugal_llm_forge.lifecycle", "--watchdog", uuid4().hex],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                **options,
            )
        deadline = time.monotonic() + startup_timeout
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"{BACKEND.name} exited early (code={proc.returncode}); check {LOG_PATH}")
            if health := get_health():
                touch_activity()
                return health
            time.sleep(0.25)
        raise TimeoutError(f"Timed out waiting {startup_timeout:.0f}s for {BACKEND.name} at {HEALTH_URL}")


def stop_server() -> bool:
    if not MANAGED or not OWNER.is_file():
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
