import os
from pathlib import Path

from . import base

name = "fermion"
binary_env = "FERMION_BIN"
default_port = 8000
DEFAULT_ARGS = [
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


def executable():
    return os.path.expanduser(os.getenv(binary_env) or base.which(name) or "~/.local/bin/fermion")


def doctor_check():
    return bool(base.which(executable()))


def parse_health(payload):
    if base.parse_health(payload) and payload.get("model") == os.getenv("FRUGAL_LLM_MODEL", "neutrino-2"):
        return payload


def fermion_entry(binary) -> list[str]:
    """Return the command for Fermion, through pinned_serve if its interpreter is known."""
    try:
        with open(binary, "rb") as script:
            first = script.readline(4096)
    except OSError:
        return [binary]
    python = os.fsdecode(first[2:].strip()) if first.startswith(b"#!") else ""
    # Only a plain interpreter path. An env or sh wrapper says nothing about the environment.
    if os.path.basename(python).startswith("python") and os.path.isabs(python) and os.access(python, os.X_OK):
        return [python, str(Path(__file__).parents[1] / "pinned_serve.py")]
    return [binary]


def build_serve_command(profile, host, port):
    args = profile.get("lifecycle", {}).get("args", DEFAULT_ARGS)
    model = os.getenv("FRUGAL_LLM_MODEL") or profile.get("inference", {}).get("model", "neutrino-2")
    return [*fermion_entry(executable()), "serve", model, "--host", host, "--port", str(port), *args]
