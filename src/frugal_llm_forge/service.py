"""Render and manage the macOS LaunchAgent."""

import os
import plistlib
import subprocess
import sys
import time
from pathlib import Path
from xml.sax.saxutils import escape

from .files import ADAPTERS, replace_file

LABEL = "com.frugal-llm-forge.server"
BOOTSTRAP_TRIES = 20
ACTIONS = ("print", "install", "uninstall", "start", "stop", "restart", "reload", "status")


def render():
    from . import lifecycle

    template = (ADAPTERS / "launchd" / (LABEL + ".plist")).read_text(encoding="utf-8")
    entry = "\n".join(f"\t\t<string>{escape(part)}</string>" for part in lifecycle.serve_command())
    text = template.replace("__HOME__", escape(str(Path.home()))).replace("\t\t<string>__COMMAND__</string>", entry)
    plistlib.loads(text.encode())
    return text


def service(action, dry_run=False, reload=False):
    if action == "print":
        print(render(), end="")
        return 0
    if sys.platform != "darwin":
        print(
            "LaunchAgent management requires macOS. Use frugal-llm serve or your native service manager."
        )
        return 0
    path = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
    domain = f"gui/{os.getuid()}"
    target = f"{domain}/{LABEL}"

    def run(*args, check=True):
        if dry_run:
            print("launchctl", *args)
            return 0
        return subprocess.run(["launchctl", *args], check=check).returncode

    if action == "install":
        if dry_run:
            print("Install", path)
            print(render(), end="")
        else:
            (Path.home() / ".fermion/logs").mkdir(parents=True, exist_ok=True)
            replace_file(path, render())
        if not reload:
            return 0
        action = "reload"
    if action == "status":
        return run("print", target, check=False)
    if action in ("reload", "uninstall", "stop"):
        run("bootout", target, check=False)
        if action == "uninstall":
            if dry_run:
                print("Remove", path)
            else:
                path.unlink(missing_ok=True)
        if action != "reload":
            return 0
    if action in ("reload", "start"):
        # bootout returns before the old server is gone. Until then bootstrap fails.
        for attempt in range(BOOTSTRAP_TRIES):
            try:
                run("bootstrap", domain, str(path))
                break
            except subprocess.CalledProcessError:
                if attempt == BOOTSTRAP_TRIES - 1:
                    raise
                time.sleep(1)
    return run("kickstart", "-k", target)
