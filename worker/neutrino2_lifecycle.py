#!/opt/homebrew/bin/python3.11
"""
Zero-touch on-demand lifecycle manager for local Neutrino-2 (`fermion serve`).

- `ensure_running()`: If 127.0.0.1:8000 is down, starts `fermion serve neutrino-2`
  (131K, Fermion-KV Compact, effort=low) in the background, waits ~1s until
  /health is ready, and spawns a lightweight idle watchdog.
- `touch_activity()`: Records the latest request timestamp (/tmp/neutrino2_last_used).
- Idle watchdog: Optional (`NEUTRINO2_IDLE_STOP_SEC`, default `0` = always-on).
  When > 0 and `/health` reports `queue.running == 0`, cleanly terminates
  `fermion serve` so a 24 GB MacBook reclaims ~6-7 GB RAM automatically.
"""

from __future__ import annotations

import errno
import fcntl
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HOST = os.environ.get("NEUTRINO2_HOST", "127.0.0.1")
PORT = int(os.environ.get("NEUTRINO2_PORT", "8000"))
HEALTH_URL = f"http://{HOST}:{PORT}/health"
FERMION_BIN = os.path.expanduser(os.environ.get("FERMION_BIN", "~/.local/bin/fermion"))
LOG_PATH = Path(os.path.expanduser("~/.fermion/logs/neutrino2-serve.log"))
PID_FILE = Path("/tmp/neutrino2_server.pid")
WATCHDOG_PID_FILE = Path("/tmp/neutrino2_watchdog.pid")
START_LOCK_FILE = Path("/tmp/neutrino2_start.lock")
LAST_USED_FILE = Path("/tmp/neutrino2_last_used")
IDLE_STOP_SEC = int(os.environ.get("NEUTRINO2_IDLE_STOP_SEC", "0"))


def touch_activity() -> None:
    try:
        LAST_USED_FILE.write_text(f"{time.time():.3f}\n", encoding="utf-8")
    except Exception:
        pass


def get_health(timeout: float = 1.5) -> dict | None:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=timeout) as r:
            if r.status == 200:
                data = json.loads(r.read().decode("utf-8"))
                if data.get("status") == "ok" and data.get("model") == "neutrino-2":
                    return data
    except Exception:
        pass
    return None


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _spawn_watchdog(server_pid: int, idle_sec: int) -> None:
    if idle_sec <= 0:
        return
    try:
        if WATCHDOG_PID_FILE.exists():
            old_pid = int(WATCHDOG_PID_FILE.read_text().strip())
            if _pid_alive(old_pid):
                os.kill(old_pid, signal.SIGTERM)
    except Exception:
        pass

    env = os.environ.copy()
    env["NEUTRINO2_IDLE_STOP_SEC"] = str(idle_sec)
    proc = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "--watchdog", str(server_pid)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=env,
    )
    try:
        WATCHDOG_PID_FILE.write_text(f"{proc.pid}\n", encoding="utf-8")
    except Exception:
        pass


def ensure_running(startup_timeout: float = 45.0) -> dict:
    """Ensure local Neutrino-2 server is running and ready; auto-start if stopped."""
    touch_activity()
    h = get_health(timeout=1.0)
    if h is not None:
        return h

    START_LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(START_LOCK_FILE, "w") as lock_f:
        fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
        try:
            # Re-check after acquiring start lock (another caller may have just started it)
            h = get_health(timeout=1.0)
            if h is not None:
                touch_activity()
                return h

            LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            log_file = open(LOG_PATH, "a", encoding="utf-8")
            env = os.environ.copy()
            env["PATH"] = f"{os.path.expanduser('~/.local/bin')}:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
            cmd = [
                FERMION_BIN,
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
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                env=env,
            )
            log_file.close()
            PID_FILE.write_text(f"{proc.pid}\n", encoding="utf-8")
            touch_activity()

            deadline = time.monotonic() + startup_timeout
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    raise RuntimeError(f"fermion serve exited early (code={proc.returncode}); check {LOG_PATH}")
                h = get_health(timeout=1.5)
                if h is not None:
                    _spawn_watchdog(proc.pid, IDLE_STOP_SEC)
                    touch_activity()
                    return h
                time.sleep(0.25)
            raise TimeoutError(f"Timed out waiting {startup_timeout:.0f}s for Neutrino-2 at {HEALTH_URL}")
        finally:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)


def stop_server() -> bool:
    stopped = False
    pids: set[int] = set()
    h = get_health(timeout=1.0)
    if h and isinstance(h.get("pid"), int):
        pids.add(h["pid"])
    try:
        if PID_FILE.exists():
            pids.add(int(PID_FILE.read_text().strip()))
    except Exception:
        pass

    for pid in pids:
        if not _pid_alive(pid):
            continue
        try:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        except Exception:
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:
                pass
        stopped = True

    if stopped:
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            if not any(_pid_alive(p) for p in pids):
                break
            time.sleep(0.2)
        for pid in pids:
            if _pid_alive(pid):
                try:
                    os.killpg(os.getpgid(pid), signal.SIGKILL)
                except Exception:
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except Exception:
                        pass

    for f in (PID_FILE, WATCHDOG_PID_FILE):
        try:
            f.unlink(missing_ok=True)
        except Exception:
            pass
    return stopped


def run_watchdog(server_pid: int) -> int:
    idle_sec = max(5, int(os.environ.get("NEUTRINO2_IDLE_STOP_SEC", "900")))
    poll = min(15.0, max(1.0, idle_sec / 6.0))
    while True:
        time.sleep(poll)
        if not _pid_alive(server_pid):
            return 0
        try:
            last_used = float(LAST_USED_FILE.read_text().strip())
        except Exception:
            last_used = time.time()
        idle = time.time() - last_used
        if idle < idle_sec:
            continue
        # Never terminate while inference is actively running or queued
        h = get_health(timeout=2.0)
        if h is None:
            if not _pid_alive(server_pid):
                return 0
            continue
        q = h.get("queue") or {}
        if int(q.get("running", 0)) > 0 or int(q.get("waiting", 0)) > 0:
            touch_activity()
            continue
        # Re-check last_used right before shutting down
        try:
            if (time.time() - float(LAST_USED_FILE.read_text().strip())) < idle_sec:
                continue
        except Exception:
            pass
        stop_server()
        return 0


def main() -> int:
    if len(sys.argv) >= 3 and sys.argv[1] == "--watchdog":
        return run_watchdog(int(sys.argv[2]))
    if len(sys.argv) >= 2 and sys.argv[1] == "stop":
        stopped = stop_server()
        print(json.dumps({"stopped": stopped}))
        return 0
    if len(sys.argv) >= 2 and sys.argv[1] == "status":
        h = get_health(timeout=1.5)
        if h is None:
            print(json.dumps({"status": "sleeping", "idle_stop_sec": IDLE_STOP_SEC}))
            return 0
        print(json.dumps({"status": "running", "pid": h.get("pid"), "resident_gb": h.get("resident_gb"), "idle_stop_sec": IDLE_STOP_SEC}))
        return 0
    h = ensure_running()
    print(json.dumps({"status": "ready", "pid": h.get("pid"), "resident_gb": h.get("resident_gb"), "idle_stop_sec": IDLE_STOP_SEC}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
