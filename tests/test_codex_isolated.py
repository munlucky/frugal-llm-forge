import os
import plistlib
import shutil
import subprocess
import sys
import tomllib
from unittest.mock import MagicMock

import pytest
import tomlkit

from neutrino2_kit import apply_local, cli, service, sync_config
from neutrino2_kit.files import ADAPTERS


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    home = tmp_path / "test & home"
    home.mkdir()
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, str(home))
    monkeypatch.setenv("PRIMARY_CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("NEUTRINO2_CODEX_HOME", str(home / "isolated"))
    monkeypatch.setenv("NEUTRINO2_CODEX_EXCLUDED_MCPS", "blocked, another")
    monkeypatch.delenv("NEUTRINO2_PROXY_PORT", raising=False)
    return home


def test_sync(home, monkeypatch):
    src = home / ".codex"
    src.mkdir()
    (src / "auth.json").write_text("private")
    config = {
        "model": "other",
        "approval_policy": "on-request",
        "agents": {"enabled": True},
        "projects": {str(home): {"trust_level": "trusted"}, str(home / "work"): {"trust_level": "trusted"}},
        "hooks": {"state": {str(src / "hooks.json") + ":event": {"enabled": True}}},
        "mcp_servers": {
            name: {"command": "tool"}
            for name in ("ok", "blocked", "another", "neutrino2-worker", "node_repl", "computer-use")
        },
    }
    config["mcp_servers"]["missing"] = {"args": ["--script", str(src / "missing")]}
    original = tomlkit.dumps(config)
    (src / "config.toml").write_text(original, encoding="utf-8")
    assert sync_config.sync_config()["synced_mcps"] == ["ok"]
    dst = home / "isolated"
    assert not (dst / "auth.json").exists()
    parsed = tomllib.loads((dst / "config.toml").read_text(encoding="utf-8"))
    assert parsed["model"] == "neutrino-2"
    assert "profiles" not in parsed
    profile = tomllib.loads((dst / "neutrino2-local.config.toml").read_text(encoding="utf-8"))
    assert profile["model"] == "neutrino-2"
    assert profile["model_provider"] == "neutrino2_local"
    assert parsed["approval_policy"] == "on-request"
    assert parsed["agents"] == {"enabled": False}
    assert parsed["projects"][str(home)]["trust_level"] == "untrusted"
    assert parsed["projects"][str(home / "work")]["trust_level"] == "trusted"
    assert str(dst / "hooks.json") + ":event" in parsed["hooks"]["state"]
    assert not sync_config.sync_config()["changed"]
    monkeypatch.setenv("NEUTRINO2_CODEX_EXCLUDED_MCPS", "ok")
    assert sync_config.sync_config()["synced_mcps"] == ["blocked", "another"]
    assert (src / "config.toml").read_text(encoding="utf-8") == original


def test_primary_guard(home, monkeypatch):
    monkeypatch.setenv("NEUTRINO2_CODEX_HOME", str(home / ".codex"))
    with pytest.raises(ValueError):
        sync_config.sync_config()


def test_plist_template_is_valid_before_rendering():
    template = plistlib.loads((ADAPTERS / "launchd/com.fermion.neutrino2.plist").read_bytes())
    assert template["ProgramArguments"][:2] == ["__FERMION__", "serve"]
    assert "__FERMION__" not in service.render()


def test_service(home, monkeypatch, capsys):
    launch = MagicMock()
    monkeypatch.setattr(service.subprocess, "run", launch)
    monkeypatch.setattr(service.sys, "platform", "linux")
    cli.main(["service", "install"])
    assert "macOS" in capsys.readouterr().out
    cli.main(["service", "--print"])
    rendered = plistlib.loads(capsys.readouterr().out.encode())
    assert rendered["EnvironmentVariables"]["HOME"] == str(home)
    assert rendered["ProgramArguments"][1:] == cli.lifecycle.serve_command()[1:]
    monkeypatch.setattr(service.sys, "platform", "darwin")
    monkeypatch.setattr(service.os, "getuid", lambda: 500, raising=False)
    cli.main(["service", "install", "--reload", "--dry-run"])
    assert not list(home.iterdir())
    launch.assert_not_called()
    cli.main(["service", "install", "--reload"])
    path = home / "Library/LaunchAgents/com.fermion.neutrino2.plist"
    assert plistlib.loads(path.read_bytes()) == rendered
    assert [c.args[0][1] for c in launch.call_args_list] == ["bootout", "bootstrap", "kickstart"]
    cli.main(["service", "uninstall"])
    assert not path.exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX migration")
def test_apply_twice(tmp_path, home, monkeypatch):
    root = tmp_path / "checkout"
    old = root / "codex-home"
    dst = home / "isolated"
    for folder in (old, dst):
        (folder / "sessions").mkdir(parents=True)
        (folder / "sessions/log").write_text(folder.name)
    (old / "state.sqlite").write_bytes(b"database")
    (old / "skills").mkdir()
    (old / "skills/local").write_text("keep")
    (home / ".fermion").mkdir()
    shim = home / ".fermion/neutrino2_worker_mcp.py"
    shim.symlink_to(root / "old-worker")
    monkeypatch.setattr(apply_local, "service", MagicMock(return_value=0))
    for _ in range(2):
        assert apply_local.apply(root) == 0
    assert not old.exists()
    assert (dst / "state.sqlite").read_bytes() == b"database"
    assert (dst / "sessions/log").read_text() == "isolated"
    assert [p.read_text() for p in dst.glob("sessions/log.bak-*")] == ["codex-home"]
    assert [p.read_text() for p in dst.glob("skills.bak-*/local")] == ["keep"]
    assert (dst / "skills").is_symlink()
    assert not shim.is_symlink()
    for base in (".gemini/config", ".claude", ".codex"):
        assert (home / base / "skills/neutrino2-worker/SKILL.md").is_file()
    for name in ("neutrino2_worker_mcp.py", "neutrino2_lifecycle.py"):
        subprocess.run([sys.executable, str(shim.with_name(name)), "--help"], check=True)
    fake = tmp_path / "codex"
    fake.write_text('#!/bin/sh\necho "$CODEX_HOME" "$@"\n')
    fake.chmod(0o755)
    monkeypatch.setenv("CODEX_BIN", str(fake))
    output = subprocess.check_output([str(home / ".local/bin/codex-neutrino2"), "--help"], text=True)
    assert str(dst) + " --profile neutrino2-local --help" in output


@pytest.mark.skipif(not shutil.which("sh"), reason="shell required")
def test_script_dry_run(home):
    subprocess.run(
        ["sh", str(ADAPTERS.parent / "scripts/apply-local.sh"), "--dry-run", "--reload"], check=True
    )
    assert not list(home.iterdir())


@pytest.mark.skipif(os.name == "nt", reason="POSIX launcher")
def test_launcher_routing(tmp_path, home, monkeypatch):
    tools = tmp_path / "bin"
    tools.mkdir()
    for name, script in {
        "codex": 'echo "$CODEX_HOME" "$@"',
        "curl": 'echo "$@" >> "$HOME/probes"',
        "probe": 'if [ "$1" = "-" ]; then echo "$STATE"; fi',
        "kit": 'echo "$@" >> "$HOME/actions"',
    }.items():
        tool = tools / name
        tool.write_text("#!/bin/sh\n" + script + "\n")
        tool.chmod(0o755)
    monkeypatch.setenv("PATH", str(tools) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("NEUTRINO2_KIT", "kit")
    monkeypatch.setenv("NEUTRINO2_PYTHON", "probe")
    monkeypatch.setenv("CODEX_BIN", "codex")
    monkeypatch.setenv("STATE", "FOREIGN")
    args = ["sh", str(ADAPTERS / "codex-isolated/codex-neutrino2"), "exec", "test"]
    assert subprocess.run(args, check=False).returncode == 69
    assert not (home / "probes").exists()
    monkeypatch.setenv("STATE", "ABSENT")
    output = subprocess.check_output(args, text=True)
    assert 'model="neutrino-2"' in output and 'model_provider="neutrino2_local"' in output
    assert (home / "actions").read_text().splitlines() == ["sync --quiet", "sync --quiet", "serve start"]
    assert "127.0.0.1:8001/_proxy_health" in (home / "probes").read_text()


@pytest.mark.parametrize("failures", [2, 99])
def test_reload_waits_for_the_old_server(home, monkeypatch, failures):
    calls = []

    def launchctl(command, check):
        calls.append(command[1])
        if command[1] == "bootstrap" and calls.count("bootstrap") <= failures:
            raise service.subprocess.CalledProcessError(5, command)
        return MagicMock(returncode=0)

    monkeypatch.setattr(service.subprocess, "run", launchctl)
    monkeypatch.setattr(service.sys, "platform", "darwin")
    monkeypatch.setattr(service.os, "getuid", lambda: 500, raising=False)
    monkeypatch.setattr(service.time, "sleep", lambda seconds: None)
    if failures == 99:
        with pytest.raises(service.subprocess.CalledProcessError):
            service.service("reload")
        assert calls.count("bootstrap") == service.BOOTSTRAP_TRIES
    else:
        service.service("reload")
        assert calls == ["bootout", "bootstrap", "bootstrap", "bootstrap", "kickstart"]


def test_codex_profile(monkeypatch):
    monkeypatch.delenv("NEUTRINO2_CODEX_EXCLUDED_MCPS", raising=False)
    monkeypatch.delenv("NEUTRINO2_CODEX_PROFILE", raising=False)
    assert "playwright" in sync_config._excluded()
    monkeypatch.setenv("NEUTRINO2_CODEX_PROFILE", "browser")
    assert "playwright" not in sync_config._excluded()
    monkeypatch.setenv("NEUTRINO2_CODEX_PROFILE", "typo")
    with pytest.raises(ValueError):
        sync_config._excluded()
