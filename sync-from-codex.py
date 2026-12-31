#!/opt/homebrew/bin/python3.11
"""
Live-sync compatible settings, skills, rules, agents, and MCP servers from
~/.codex into the isolated Neutrino-2 Codex home (<repo-root>/codex-home).

- Symlinks skills/, rules/, agents/, AGENTS.md, AGENTS.override.md, hooks.json so
  updates in the primary account are picked up immediately.
- Regenerates codex-home/config.toml from ~/.codex/config.toml whenever changed,
  excluding cloud-only / non-local items (auth, ChatGPT app plugins/memories,
  web_search non-function tool, ChatGPT desktop node_repl/computer-use, and
  self-referential neutrino2-worker).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tomllib
from pathlib import Path
from typing import Any

SRC_HOME = Path(os.environ.get("PRIMARY_CODEX_HOME", "~/.codex")).expanduser()
ROOT = Path(__file__).resolve().parent
DST_HOME = ROOT / "codex-home"
STAMP_FILE = DST_HOME / ".sync-from-codex.stamp"

# Directories and files to live-symlink from ~/.codex into codex-home
SYMLINK_ITEMS = [
    "skills",
    "rules",
    "agents",
    "AGENTS.md",
    "AGENTS.override.md",
    "hooks.json",
]

# Top-level scalar settings inherited from ~/.codex/config.toml
INHERITED_SCALARS = [
    "personality",
    "approval_policy",
    "approvals_reviewer",
    "sandbox_mode",
    "developer_instructions",
]

# MCP servers excluded from the isolated Neutrino-2 CLI:
# - neutrino2-worker: self-referential (would deadlock on single-slot Neutrino-2 lock)
# - qwen4-worker / nemotron: retired/separate local backends
# - node_repl / computer-use: bound to ChatGPT Desktop App runtime
EXCLUDED_MCP_SERVERS = {
    "neutrino2-worker",
    "qwen4-worker",
    "nemotron",
    "node_repl",
    "computer-use",
}


def _toml_key(key: str) -> str:
    if key and all(c.isalnum() or c in "-_" for c in key):
        return key
    return json.dumps(key, ensure_ascii=False)


def _toml_value(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        return repr(val)
    if isinstance(val, str):
        if "\n" in val and '"""' not in val:
            escaped = val.replace("\\", "\\\\")
            return f'"""\n{escaped}"""'
        return json.dumps(val, ensure_ascii=False)
    if isinstance(val, list):
        return "[" + ", ".join(_toml_value(v) for v in val) + "]"
    if isinstance(val, dict):
        items = ", ".join(f"{_toml_key(k)} = {_toml_value(v)}" for k, v in val.items())
        return "{ " + items + " }"
    raise TypeError(f"Unsupported TOML value type: {type(val)}")


def _emit_table(lines: list[str], path: list[str], table: dict[str, Any]) -> None:
    scalars: list[tuple[str, Any]] = []
    subtables: list[tuple[str, dict[str, Any]]] = []
    for k, v in table.items():
        if isinstance(v, dict):
            subtables.append((k, v))
        else:
            scalars.append((k, v))
    if path and (scalars or not subtables):
        header = ".".join(_toml_key(p) for p in path)
        lines.append(f"[{header}]")
        for k, v in scalars:
            lines.append(f"{_toml_key(k)} = {_toml_value(v)}")
        lines.append("")
    for k, sub in subtables:
        _emit_table(lines, path + [k], sub)


def ensure_symlinks() -> list[str]:
    DST_HOME.mkdir(parents=True, exist_ok=True)
    linked: list[str] = []
    for name in SYMLINK_ITEMS:
        src = SRC_HOME / name
        dst = DST_HOME / name
        if not src.exists():
            continue
        if dst.is_symlink():
            if dst.resolve() == src.resolve():
                linked.append(name)
                continue
            dst.unlink()
        elif dst.exists():
            if dst.is_dir():
                shutil.rmtree(dst)
            else:
                dst.unlink()
        dst.symlink_to(src)
        linked.append(name)
    return linked


def compute_stamp(src_cfg: Path) -> str:
    h = hashlib.sha256()
    h.update(Path(__file__).read_bytes())
    if src_cfg.exists():
        h.update(src_cfg.read_bytes())
    return h.hexdigest()


def sync_config(force: bool = False, include_mcp: bool = False) -> dict[str, Any]:
    linked = ensure_symlinks()
    src_cfg = SRC_HOME / "config.toml"
    dst_cfg = DST_HOME / "config.toml"

    stamp = compute_stamp(src_cfg) + (":mcp" if include_mcp else ":nomcp")
    if not force and dst_cfg.exists() and STAMP_FILE.exists():
        if STAMP_FILE.read_text(encoding="utf-8").strip() == stamp:
            return {"changed": False, "linked": linked}

    src_data: dict[str, Any] = {}
    if src_cfg.exists():
        src_data = tomllib.loads(src_cfg.read_text(encoding="utf-8"))

    lines: list[str] = [
        "# Auto-synced from ~/.codex/config.toml for isolated Neutrino-2 Codex CLI.",
        "# Primary ~/.codex account auth/sessions remain untouched.",
        'model = "neutrino-2"',
        'model_provider = "neutrino2_local"',
        "model_context_window = 131072",
        "model_auto_compact_token_limit = 98304",
        f'model_catalog_json = "{ROOT / "codex-models.json"}"',
        'web_search = "disabled"',
    ]

    inherited_keys: list[str] = []
    for key in INHERITED_SCALARS:
        if key in src_data:
            lines.append(f"{_toml_key(key)} = {_toml_value(src_data[key])}")
            inherited_keys.append(key)
    lines.append("")

    # Features: enforce local-safe flags while inheriting hooks
    src_features = src_data.get("features") if isinstance(src_data.get("features"), dict) else {}
    features = {
        "apps": False,
        "plugins": False,
        "memories": False,
        "goals": False,
        "js_repl": False,
        "hooks": bool(src_features.get("hooks", True)),
    }
    _emit_table(lines, ["features"], features)
    _emit_table(lines, ["agents"], {"enabled": False})

    # Local Neutrino-2 provider via Responses API namespace-flattening proxy (127.0.0.1:8001 -> 8000)
    provider = {
        "name": "Neutrino-2 26.4B (local Fermion Metal 4)",
        "base_url": "http://127.0.0.1:8001/v1",
        "wire_api": "responses",
        "model_catalog_url": "http://127.0.0.1:8001/v1/models",
        "stream_idle_timeout_ms": 300000,
        "request_max_retries": 0,
        "stream_max_retries": 0,
    }
    _emit_table(lines, ["model_providers", "neutrino2_local"], provider)

    # Compatible MCP servers from primary account (enabled now that the proxy flattens
    # Codex v0.180+ `type: "namespace"` tools for Fermion `/v1/responses`).
    synced_mcps: list[str] = []
    src_mcps = src_data.get("mcp_servers")
    if isinstance(src_mcps, dict):
        for name, cfg in src_mcps.items():
            if name in EXCLUDED_MCP_SERVERS or not isinstance(cfg, dict):
                continue
            # Skip MCP servers whose local script path does not exist (prevents startup warnings)
            args = cfg.get("args")
            if isinstance(args, list) and args and isinstance(args[0], str) and args[0].startswith("/") and not Path(args[0]).exists():
                continue
            _emit_table(lines, ["mcp_servers", name], cfg)
            synced_mcps.append(name)

    # Trusted project directories from primary account.
    # Never mark $HOME as trusted here: if cwd == ~, Codex would load ~/.codex/config.toml
    # as a project-level override and clobber model/provider/MCPs with the primary account!
    home_dir = str(Path.home().resolve())
    src_projects = src_data.get("projects")
    project_count = 0
    if isinstance(src_projects, dict):
        for proj_path, proj_cfg in src_projects.items():
            if not isinstance(proj_cfg, dict):
                continue
            if str(Path(proj_path).expanduser().resolve()) == home_dir:
                _emit_table(lines, ["projects", proj_path], {"trust_level": "untrusted"})
                continue
            _emit_table(lines, ["projects", proj_path], proj_cfg)
            project_count += 1

    # Re-key hooks.state entries to point to codex-home/hooks.json
    src_hooks = src_data.get("hooks")
    if isinstance(src_hooks, dict) and isinstance(src_hooks.get("state"), dict):
        src_hooks_path = str(SRC_HOME / "hooks.json")
        dst_hooks_path = str(DST_HOME / "hooks.json")
        rekeyed_state: dict[str, Any] = {}
        for hook_key, hook_val in src_hooks["state"].items():
            new_key = hook_key.replace(src_hooks_path, dst_hooks_path)
            rekeyed_state[new_key] = hook_val
        if rekeyed_state:
            _emit_table(lines, ["hooks", "state"], rekeyed_state)

    dst_cfg.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    STAMP_FILE.write_text(stamp + "\n", encoding="utf-8")
    return {
        "changed": True,
        "linked": linked,
        "inherited_scalars": inherited_keys,
        "synced_mcps": synced_mcps,
        "trusted_projects": project_count,
    }


def main() -> int:
    force = "--force" in sys.argv
    quiet = "--quiet" in sys.argv
    include_mcp = "--include-mcp" in sys.argv
    result = sync_config(force=force, include_mcp=include_mcp)
    if not quiet:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
