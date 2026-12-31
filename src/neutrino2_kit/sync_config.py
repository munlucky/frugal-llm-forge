"""Build a local-only Codex configuration without copying primary credentials."""

import argparse
import json
import os
import tomllib
from pathlib import Path

import tomlkit

from .files import ADAPTERS, backup_path, replace_file

LINKS = ("skills", "rules", "agents", "AGENTS.md", "AGENTS.override.md", "hooks.json")
INHERIT = ("personality", "approval_policy", "approvals_reviewer", "sandbox_mode", "developer_instructions")


def primary_home():
    return Path(os.getenv("PRIMARY_CODEX_HOME", "~/.codex")).expanduser().resolve()


def isolated_home():
    dst = Path(os.getenv("NEUTRINO2_CODEX_HOME", "~/.fermion/codex-home")).expanduser().resolve()
    src = primary_home()
    if dst == Path.home().resolve() or dst.is_relative_to(src) or src.is_relative_to(dst):
        raise ValueError("Choose a separate NEUTRINO2_CODEX_HOME outside the primary Codex home")
    return dst


def local_config():
    base = f"http://127.0.0.1:{int(os.getenv('NEUTRINO2_PROXY_PORT', '8001'))}/v1"
    model = {
        "model": "neutrino-2",
        "model_provider": "neutrino2_local",
        "model_context_window": 131072,
        "model_auto_compact_token_limit": 98304,
    }
    return {
        **model,
        "model_catalog_json": str(ADAPTERS / "codex-isolated/codex-models.json"),
        "web_search": "disabled",
        "features": {
            "apps": False,
            "plugins": False,
            "memories": False,
            "goals": False,
            "js_repl": False,
            "hooks": True,
        },
        "agents": {"enabled": False},
        "model_providers": {
            "neutrino2_local": {
                "name": "Neutrino-2 (local Fermion)",
                "base_url": base,
                "wire_api": "responses",
                "model_catalog_url": base + "/models",
                "stream_idle_timeout_ms": 300000,
                "request_max_retries": 0,
                "stream_max_retries": 0,
            }
        },
        "projects": {str(Path.home().resolve()): {"trust_level": "untrusted"}},
    }


def sync_config(force=False, include_mcp=False):
    src, dst = primary_home(), isolated_home()
    cfg = src / "config.toml"
    data = tomllib.loads(cfg.read_text(encoding="utf-8")) if cfg.exists() else {}
    result = local_config()
    result.update({k: data[k] for k in INHERIT if k in data})
    result["features"]["hooks"] = bool(data.get("features", {}).get("hooks", True))
    excluded = {"neutrino2-worker", "node_repl", "computer-use"}
    excluded.update(x.strip() for x in os.getenv("NEUTRINO2_CODEX_EXCLUDED_MCPS", "").split(","))
    servers = {}
    for name, server in data.get("mcp_servers", {}).items():
        if name in excluded or not isinstance(server, dict):
            continue
        paths = [server.get("command"), server.get("cwd"), *server.get("args", [])]
        if any(
            isinstance(p, str) and Path(p).expanduser().is_absolute() and not Path(p).expanduser().exists()
            for p in paths
        ):
            continue
        servers[name] = server
    if servers:
        result["mcp_servers"] = servers
    for path, project in data.get("projects", {}).items():
        if isinstance(project, dict):
            result["projects"][path] = (
                {"trust_level": "untrusted"}
                if Path(path).expanduser().resolve() == Path.home().resolve()
                else project
            )
    hooks = data.get("hooks", {}).get("state", {})
    if hooks:
        result["hooks"] = {
            "state": {
                k.replace(str(src / "hooks.json"), str(dst / "hooks.json")): v for k, v in hooks.items()
            }
        }
    text = tomlkit.dumps(result)
    dst.mkdir(parents=True, exist_ok=True)
    linked = []
    for name in LINKS:
        source, target = src / name, dst / name
        if not source.exists():
            continue
        if not target.is_symlink() or target.resolve() != source.resolve():
            if target.exists() or target.is_symlink():
                target.rename(backup_path(target))
            target.symlink_to(source, target_is_directory=source.is_dir())
        linked.append(name)
    changed = replace_file(dst / "config.toml", text)
    profile_path = dst / "neutrino2-local.config.toml"
    if not profile_path.exists():
        profile_cfg = {
            "model": "neutrino-2",
            "model_provider": "neutrino2_local",
            "model_context_window": 131072,
            "model_auto_compact_token_limit": 98304,
        }
        replace_file(profile_path, tomlkit.dumps(profile_cfg))
    return {
        "changed": changed,
        "linked": linked,
        "synced_mcps": list(servers),
        "inherited_scalars": [k for k in INHERIT if k in data],
        "trusted_projects": len(result["projects"]) - 1,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--include-mcp", action="store_true")
    args = parser.parse_args(argv)
    result = sync_config(args.force, args.include_mcp)
    if not args.quiet:
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
