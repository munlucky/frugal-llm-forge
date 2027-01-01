import io
import json
import subprocess
import sys
from unittest.mock import MagicMock

import pytest

from frugal_llm_forge import cli
from frugal_llm_forge import lifecycle as life
from frugal_llm_forge.locking import file_lock


def test_lock(tmp_path):
    path = tmp_path / "nested/lock"
    with file_lock(path):
        subprocess.run(
            [
                sys.executable,
                "-c",
                """
import sys
from pathlib import Path
from frugal_llm_forge.locking import file_lock
try:
    with file_lock(Path(sys.argv[1]), 0.1):
        raise AssertionError('lock was not exclusive')
except TimeoutError:
    pass
""",
                str(path),
            ],
            check=True,
            timeout=10,
        )
    with file_lock(path, 0):
        pass


@pytest.mark.parametrize(
    "data,ok",
    [
        (b'{"status":"ok","model":"neutrino-2"}', True),
        (b'{"status":"ok","model":"other"}', False),
        (b"[]", False),
        (b"bad", False),
    ],
)
def test_health(monkeypatch, data, ok):
    response = io.BytesIO(data)
    response.status = 200
    monkeypatch.setattr(life.urllib.request, "urlopen", lambda *a, **kw: response)
    assert bool(life.get_health()) is ok


def test_command():
    assert life.serve_command()[len(life.fermion_entry()):] == [
        "serve",
        "neutrino-2",
        "--host",
        "127.0.0.1",
        "--port",
        "8000",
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


@pytest.fixture
def state(monkeypatch, tmp_path):
    for name, path in {
        "STATE": tmp_path,
        "LAST_USED_FILE": tmp_path / "used",
        "OWNER": tmp_path / "owner",
        "START_LOCK_FILE": tmp_path / "start",
        "LOG_PATH": tmp_path / "log",
    }.items():
        monkeypatch.setattr(life, name, path)


def test_recheck_under_lock(state, monkeypatch):
    health = {"pid": 12}
    monkeypatch.setattr(life, "get_health", MagicMock(side_effect=[None, health]))
    monkeypatch.setattr(life.subprocess, "Popen", lambda *a, **kw: pytest.fail("duplicate start"))
    assert life.ensure_running() == health


def test_watchdog(state, monkeypatch):
    monkeypatch.setattr(life, "_idle", lambda: True)
    h = {"pid": 22, "queue": {"running": 1, "waiting": 0}}
    monkeypatch.setattr(life, "get_health", lambda **kwargs: h)
    assert not life._should_stop(22)
    h["queue"] = {"running": 0, "waiting": 1}
    assert not life._should_stop(22)
    h["queue"]["waiting"] = 0
    assert not life._should_stop(23)
    assert life._should_stop(22)
    monkeypatch.setattr(life, "_idle", MagicMock(side_effect=[True, False]))
    assert not life._should_stop(22)


def test_only_stop_child(state, monkeypatch):
    monkeypatch.setattr(life, "get_health", lambda: {"pid": 1})
    assert not life.stop_server()
    popen = MagicMock()
    child = popen.return_value.__enter__.return_value
    child.poll.return_value = None
    child.wait.return_value = 0
    monkeypatch.setattr(life.subprocess, "Popen", popen)
    monkeypatch.setattr(life, "_should_stop", lambda pid: True)
    assert life.run_watchdog("owned") == 0
    child.terminate.assert_called_once()
    assert not life.OWNER.exists()
    if life.os.name == "nt":
        assert popen.call_args.kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW


def test_no_window_options_simulated_windows(monkeypatch):
    # The flag constants fall back to their documented values, so the
    # Windows branch is covered on macOS/Linux CI too.
    monkeypatch.setattr(life.os, "name", "nt")
    assert life.no_window_options() == {"creationflags": 0x08000000}
    monkeypatch.setattr(life.os, "name", "posix")
    assert life.no_window_options() == {}


def test_status_no_wake(monkeypatch, capsys):
    monkeypatch.setattr(life, "get_health", lambda: None)
    monkeypatch.setattr(life, "ensure_running", lambda: pytest.fail("unexpected wake"))
    assert cli.main(["status"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "sleeping"


def test_supervised_start(state, monkeypatch):
    health = {"pid": 12}
    monkeypatch.setattr(life, "get_health", MagicMock(side_effect=[None, None, health]))
    popen = MagicMock()
    popen.return_value.poll.return_value = None
    monkeypatch.setattr(life.subprocess, "Popen", popen)
    assert life.ensure_running() == health
    assert popen.call_args.args[0][:4] == [sys.executable, "-m", "frugal_llm_forge.lifecycle", "--watchdog"]
    if life.os.name == "nt":
        flags = popen.call_args.kwargs["creationflags"]
        assert flags & subprocess.CREATE_NO_WINDOW
        assert flags & subprocess.CREATE_NEW_PROCESS_GROUP
        assert not (flags & subprocess.DETACHED_PROCESS)
    assert life.LAST_USED_FILE.exists()


def test_owned_stop(state, monkeypatch):
    life.OWNER.write_text("session")

    def acknowledge(_):
        assert life.OWNER.read_text() == "stop:session"
        life.OWNER.unlink()

    monkeypatch.setattr(life.time, "sleep", acknowledge)
    assert life.stop_server()


def test_doctor(monkeypatch, capsys):
    monkeypatch.setattr(cli.shutil, "which", lambda name: name if name == "git" else None)
    monkeypatch.setattr(life.BACKEND, "doctor_check", lambda: False)
    assert cli.main(["doctor"]) == 1
    assert json.loads(capsys.readouterr().out) == {"fermion": False, "git": "git"}


def test_serve(monkeypatch, capsys):
    monkeypatch.setattr(life, "ensure_running", lambda: {"pid": 42})
    assert cli.main(["serve", "start"]) == 0
    assert json.loads(capsys.readouterr().out)["pid"] == 42
    monkeypatch.setattr(life, "stop_server", lambda: False)
    assert cli.main(["serve", "stop"]) == 0
    assert json.loads(capsys.readouterr().out) == {"stopped": False}
