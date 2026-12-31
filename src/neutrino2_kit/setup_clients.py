"""Print client snippets by default. Only explicit writes touch client files."""

import json
import os
from pathlib import Path

import tomlkit

from .files import replace_file
from .sync_config import isolated_home, local_config, primary_home

WRITABLE = ("claude", "codex", "antigravity", "codex-isolated")
CLIENTS = (*WRITABLE, "cursor", "windsurf", "opencode", "generic")
NAME = "neutrino2-worker"


def snippet(client):
    if client == "codex-isolated":
        return local_config()
    if client == "opencode":
        return {"mcp": {NAME: {"type": "local", "command": ["neutrino2-mcp"], "enabled": True}}}
    entry = {"command": "neutrino2-mcp", "args": []}
    if client == "claude":
        entry["type"] = "stdio"
    return {"mcp_servers" if client == "codex" else "mcpServers": {NAME: entry}}


def config_path(client):
    if client == "codex-isolated":
        return isolated_home() / "config.toml"
    if client == "codex":
        return primary_home() / "config.toml"
    if client == "claude":
        return Path(os.getenv("CLAUDE_CONFIG_DIR", "~")).expanduser() / ".claude.json"
    return Path.home() / ".gemini/antigravity/mcp_config.json"


def merge(current, patch):
    for key, value in patch.items():
        if isinstance(value, dict):
            if key not in current:
                current[key] = {}
            merge(current[key], value)
        else:
            current[key] = value


def setup(client, write=False):
    toml = client.startswith("codex")
    patch = snippet(client)
    if write:
        if client not in WRITABLE:
            raise ValueError(f"{client} supports --print only")
        path = config_path(client)
        original = path.read_text(encoding="utf-8") if path.exists() else ("" if toml else "{}")
        current = (tomlkit.parse if toml else json.loads)(original)
        merge(current, patch)
        if client == "codex-isolated":
            current.get("mcp_servers", {}).pop(NAME, None)
        patch = current
    text = tomlkit.dumps(patch) if toml else json.dumps(patch, indent=2, ensure_ascii=False) + "\n"
    if write:
        replace_file(path, text)
        print(path)
    else:
        print(text, end="")
