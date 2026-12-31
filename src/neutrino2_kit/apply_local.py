"""Install local compatibility entry points and preserve legacy state."""

import argparse
import shlex
import shutil
import sys
from pathlib import Path

from .files import ADAPTERS, backup_path, replace_file
from .service import service
from .sync_config import isolated_home, sync_config


def migrate(legacy, dst):
    if not legacy.is_dir() or legacy.is_symlink() or legacy.resolve() == dst:
        return
    if legacy.resolve().is_relative_to(dst) or dst.is_relative_to(legacy.resolve()):
        raise ValueError("Legacy and isolated homes must not overlap")
    dst.mkdir(parents=True, exist_ok=True)
    for item in legacy.iterdir():
        target = dst / item.name
        if target.exists() or target.is_symlink():
            if item.is_dir() and not item.is_symlink() and target.is_dir() and not target.is_symlink():
                migrate(item, target)
                continue
            target = backup_path(target)
        shutil.move(str(item), str(target))
    legacy.rmdir()


def apply(root, reload=False):
    home = Path.home()
    dst = isolated_home()
    migrate(root / "codex-home", dst)
    worker = home / ".fermion"
    (worker / "logs").mkdir(parents=True, exist_ok=True)
    bindir = home / ".local/bin"
    python = shlex.quote(sys.executable)
    launcher = shlex.quote(str(ADAPTERS / "codex-isolated/codex-neutrino2"))
    kit_path = Path(sys.executable).with_name("neutrino2-kit")
    if not kit_path.is_file():
        # Source-only runs have no installed console script.
        kit_path = worker / "neutrino2-kit"
        source = shlex.quote(str(Path(__file__).resolve().parents[1]))
        replace_file(
            kit_path,
            f'#!/bin/sh\nexport PYTHONPATH={source}${{PYTHONPATH:+:$PYTHONPATH}}\n'
            f'exec {python} -m neutrino2_kit.cli "$@"\n',
            executable=True,
        )
    kit = shlex.quote(str(kit_path))
    replace_file(
        bindir / "codex-neutrino2",
        f'#!/bin/sh\nexport NEUTRINO2_PYTHON={python} NEUTRINO2_KIT={kit}\nexec sh {launcher} "$@"\n',
        executable=True,
    )
    # Old clients invoke these files through python or uv run --script.
    for name, cmd in [("neutrino2_worker_mcp", "mcp"), ("neutrino2_lifecycle", "serve")]:
        shim = f"""#!/usr/bin/env python3
import os
import sys
if __name__ == "__main__":
    os.execv({sys.executable!r}, [{sys.executable!r}, "-m", "neutrino2_kit.cli", "{cmd}", *sys.argv[1:]])
"""
        if cmd == "serve":
            # Older proxies import the lifecycle file under a different Python.
            # Keep dependencies and watchdog startup in the installed interpreter.
            shim += f"""
import json
import subprocess

def _call(expr):
    code = "import json; from neutrino2_kit import lifecycle; print(json.dumps(lifecycle." + expr + "))"
    return json.loads(subprocess.check_output([{sys.executable!r}, "-c", code]))

def touch_activity():
    return _call("touch_activity()")

def ensure_running(startup_timeout=45.0):
    return _call("ensure_running(%r)" % float(startup_timeout))

def get_health(timeout=1.5):
    return _call("get_health(%r)" % float(timeout))

def stop_server():
    return _call("stop_server()")
"""
        replace_file(worker / (name + ".py"), shim, executable=True)
    skill = (ADAPTERS / "skills/neutrino2-worker/SKILL.md").read_text(encoding="utf-8")
    for base in (".gemini/config", ".claude", ".codex"):
        replace_file(home / base / "skills/neutrino2-worker/SKILL.md", skill)
    sync_config()
    return service("install", reload=reload)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()
    raise SystemExit(apply(args.root, args.reload))
