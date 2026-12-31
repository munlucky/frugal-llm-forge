"""Validate configuration and smoke-test the wheel outside the checkout."""

import json
import os
import plistlib
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLIENTS = ("claude", "codex", "antigravity", "codex-isolated", "cursor", "windsurf", "opencode", "generic")


def main():
    files = [
        *(ROOT / "examples").glob("*"),
        *(ROOT / "bench-profiles").glob("*.json"),
        ROOT / "adapters/codex-isolated/codex-models.json",
    ]
    assert len(files) >= 10
    for path in files:
        (tomllib.loads if path.suffix == ".toml" else json.loads)(path.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        env = tmp / "env"
        scripts = env / ("Scripts" if os.name == "nt" else "bin")
        python = scripts / ("python.exe" if os.name == "nt" else "python")
        subprocess.run(["uv", "build", "--wheel", "--out-dir", folder, str(ROOT)], check=True)
        (wheel,) = tmp.glob("*.whl")
        subprocess.run(["uv", "venv", "--python", sys.executable, str(env)], check=True)
        subprocess.run(["uv", "pip", "install", "--python", str(python), str(wheel)], check=True)
        home = tmp / "home"
        home.mkdir()
        clean = dict(os.environ, HOME=str(home), USERPROFILE=str(home), PYTHONUTF8="1")
        clean.pop("PYTHONPATH", None)

        def run(name, *args):
            exe = scripts / (name + ".exe" if os.name == "nt" else name)
            return subprocess.check_output([str(exe), *args], cwd=home, env=clean, encoding="utf-8")

        for name in ("neutrino2-kit", "neutrino2-mcp", "neutrino2-proxy"):
            assert "--help" in run(name, "--help")
        (home / "sample.py").write_text("def read_value():\n    return 42\n", encoding="utf-8")
        brief = json.loads(run("neutrino2-kit", "brief", "-q", "What does read_value() return?", "sample.py"))
        assert brief["mode"] == "exact" and not brief["gaps"]
        assert brief["evidence"] == [
            {"path": "sample.py", "lines": {"1": "def read_value():", "2": "    return 42"}}
        ]
        for client in CLIENTS:
            output = run("neutrino2-kit", "setup", client, "--print")
            parsed = (tomllib.loads if client.startswith("codex") else json.loads)(output)
            if client == "codex-isolated":
                catalog = Path(parsed["model_catalog_json"])
                assert catalog.resolve().is_relative_to(env.resolve())
                assert json.loads(catalog.read_text(encoding="utf-8"))["models"][0]["slug"] == "neutrino-2"
                assert (catalog.parent / "codex-neutrino2").is_file()
                assert (catalog.parents[1] / "skills/neutrino2-worker/SKILL.md").is_file()
        plist = run("neutrino2-kit", "service", "--print")
        assert plistlib.loads(plist.encode())["Label"] == "com.fermion.neutrino2"
        print(f"{wheel.name} passed CLI, client and adapter checks")


if __name__ == "__main__":
    main()
