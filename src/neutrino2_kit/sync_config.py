"""Build a local-only Codex configuration without copying primary credentials."""

import argparse
import json
import os
import stat
import sys
import time
import tomllib
from functools import lru_cache
from pathlib import Path

import tomlkit

from .files import ADAPTERS, backup_path, replace_file

LINKS = ("skills", "rules", "agents", "AGENTS.md", "AGENTS.override.md", "hooks.json")
INHERIT = ("personality", "approval_policy", "approvals_reviewer", "sandbox_mode", "developer_instructions")


def primary_home():
    return Path(os.getenv("PRIMARY_CODEX_HOME", "~/.codex")).expanduser().resolve()


def isolated_home():
    return _destination(primary_home(), Path.home().resolve())


def _destination(src, home):
    dst = Path(os.getenv("NEUTRINO2_CODEX_HOME", "~/.fermion/codex-home")).expanduser().resolve()
    return _check_destination(src, home, dst)


def _check_destination(src, home, dst):
    if dst == home or dst.is_relative_to(src) or src.is_relative_to(dst):
        raise ValueError("Choose a separate NEUTRINO2_CODEX_HOME outside the primary Codex home")
    return dst


def local_config():
    return _local_config(Path.home().resolve(), _port())


def _port():
    return int(os.getenv("NEUTRINO2_PROXY_PORT", "8001"))


def _local_config(home, port):
    base = f"http://127.0.0.1:{port}/v1"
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
        "projects": {str(home): {"trust_level": "untrusted"}},
    }


@lru_cache(maxsize=1)
def _parse(text):
    data = tomllib.loads(text)
    checks = {}
    for name, server in data.get("mcp_servers", {}).items():
        if isinstance(server, dict):
            paths = (server.get("command"), server.get("cwd"), *server.get("args", []))
            checks[name] = tuple(
                p for p in paths if isinstance(p, str) and (p.startswith("~") or os.path.isabs(p))
            )
    return data, checks


def _missing(path):
    if os.name == "posix" and path.startswith("/") and not path.endswith(("/", "/.")):
        return not os.path.exists(path)
    expanded = Path(path).expanduser()
    return expanded.is_absolute() and not expanded.exists()


def _is_home(path, home, home_stat):
    # Follow aliases afresh. Only exceptional or ambiguous paths need a full walk.
    expanded = os.path.expanduser(path) if path.startswith("~") else path or "."
    try:
        return os.path.samestat(os.stat(expanded), home_stat)
    except (FileNotFoundError, NotADirectoryError):
        if ".." not in expanded and not expanded.startswith("~"):
            return False
    except OSError:
        pass
    return Path(path).expanduser().resolve() == home


@lru_cache(maxsize=1)
def _project_groups(paths):
    # Group only literal siblings.
    groups = {}
    for path in paths:
        parent, name = os.path.split(path)
        if not parent or name in ("", ".", "..") or path.startswith("~") or ".." in parent.split(os.sep):
            parent = None
        groups.setdefault(parent, []).append((path, name))
    return groups


def _alias_candidates(parent, entries, home_stat):
    if not parent or len(entries) < 8 or os.name != "posix":
        return entries
    stamp = _directory_stamp(parent)
    key = (parent, home_stat.st_dev, home_stat.st_ino)
    cached = _alias_cache.get(key)
    if stamp and cached and cached[0] == stamp and cached[1] is entries:
        return cached[2]
    result = _scan_candidates(parent, entries, home_stat)
    if stamp and stamp == _directory_stamp(parent):
        if len(_alias_cache) >= 32:
            _alias_cache.clear()
        _alias_cache[key] = stamp, entries, result
    return result


_alias_cache = {}


def _directory_stamp(path):
    # Do not trust a timestamp in the current filesystem clock tick.
    now = time.time_ns()
    try:
        info = os.stat(path)
    except OSError:
        return None
    latest = max(info.st_mtime_ns, info.st_ctime_ns)
    # Linux may timestamp multiple operations with one coarse kernel tick.
    tick = 1_000 if sys.platform == "darwin" else 20_000_000
    if latest % 1_000_000 == 0:
        tick = 1_000_000_000
    if latest + tick >= now or not stat.S_ISDIR(info.st_mode):
        return None
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns


def _scan_candidates(parent, entries, home_stat):
    try:
        children = os.scandir(parent)
    except (FileNotFoundError, NotADirectoryError):
        return ()
    except OSError:
        return entries

    # Directory entries describe links themselves, not their targets.
    # Follow links and recheck alternate spellings whenever an alias is possible.
    ordinary = set()
    possible_alias = False
    try:
        with children:
            for index, child in enumerate(children):
                if index >= 2 * len(entries):
                    return entries
                # On Linux a bind mount can hide the inode returned by readdir.
                # Keep stat-based identity checks for those directory entries.
                if (
                    (sys.platform != "darwin" and child.is_dir(follow_symlinks=False))
                    or child.is_symlink()
                    or child.inode() == home_stat.st_ino
                ):
                    possible_alias = True
                else:
                    ordinary.add(child.name)
    except OSError:
        return entries
    if not possible_alias:
        return ()
    return tuple((path, name) for path, name in entries if name not in ordinary)


def _home_aliases(projects, home, home_stat):
    home_name = str(home)
    if home_name in projects:
        yield home_name
    for parent, entries in _project_groups(tuple(projects)).items():
        for path, _ in _alias_candidates(parent, entries, home_stat):
            if path != home_name and _is_home(path, home, home_stat):
                yield path


@lru_cache(maxsize=1)
def _render(text, src, dst, home, port, servers, aliases):
    data, _ = _parse(text)
    result = _local_config(home, port)
    result.update({k: data[k] for k in INHERIT if k in data})
    result["features"]["hooks"] = bool(data.get("features", {}).get("hooks", True))
    if servers:
        result["mcp_servers"] = {name: data["mcp_servers"][name] for name in servers}
    for path, project in data.get("projects", {}).items():
        if isinstance(project, dict):
            result["projects"][path] = {"trust_level": "untrusted"} if path in aliases else project
    hooks = data.get("hooks", {}).get("state", {})
    if hooks:
        old, new = str(Path(src) / "hooks.json"), str(Path(dst) / "hooks.json")
        result["hooks"] = {
            "state": {
                k.replace(old, new): v for k, v in hooks.items()
            }
        }
    return tomlkit.dumps(result), len(result["projects"]) - 1


@lru_cache(maxsize=1)
def _shared_prefix(src, home, dst):
    paths = (src, home, dst)
    if not all(p.startswith("/") and not p.startswith("//") and ".." not in p.split("/") for p in paths):
        return None
    prefix = Path(os.path.commonpath(paths))
    if prefix == Path("/"):
        return None
    components = tuple(str(p) for p in reversed(prefix.parents) if p != Path("/")) + (str(prefix),)
    return components, tuple(Path(p).relative_to(prefix).parts for p in paths)


def _sync_paths():
    # Cache only the spelling of the common prefix. Resolve it and check
    # every remaining component for newly introduced links on each call.
    if os.name == "posix":
        paths = (
            os.path.expanduser(os.getenv("PRIMARY_CODEX_HOME", "~/.codex")),
            os.path.expanduser("~"),
            os.path.expanduser(os.getenv("NEUTRINO2_CODEX_HOME", "~/.fermion/codex-home")),
        )
        plan = _shared_prefix(*paths)
        if plan:
            components, tails = plan
            base = components[-1]
            if any(map(os.path.islink, components)):
                base = str(Path(base).resolve())
            resolved = []
            for path, parts in zip(paths, tails):
                current = base
                for part in parts:
                    current = os.path.join(current, part)
                    if os.path.islink(current):
                        current = str(Path(path).resolve())
                        break
                resolved.append(current)
            return _checked_paths(*resolved)
    src, home = primary_home(), Path.home().resolve()
    return src, home, _destination(src, home)


@lru_cache(maxsize=1)
def _checked_paths(src, home, dst):
    src, home, dst = Path(src), Path(home), Path(dst)
    return src, home, _check_destination(src, home, dst)


_last_config = None


def _config_key(path, text):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISREG(info.st_mode):
        return (path, text, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return None


def _sync_file(path, text):
    # Only the generated output can skip a read. Never follow a replacement link.
    global _last_config
    key = _config_key(path, text)
    if key is not None and key == _last_config:
        return False
    changed = replace_file(path, text)
    _last_config = _config_key(path, text) if changed else key
    return changed


@lru_cache(maxsize=1)
def _files(src, dst):
    return (
        str(src / "config.toml"), dst / "config.toml", dst / "neutrino2-local.config.toml",
        [(name, str(src / name), str(dst / name)) for name in LINKS],
    )


_last_links = None


def _sync_links(src, dst, links):
    global _last_links
    source_stamp = _directory_stamp(src) if os.name == "posix" else None
    target_stamp = _directory_stamp(dst) if source_stamp else None
    cacheable = bool(target_stamp)
    key = src, dst, source_stamp, target_stamp
    cached = _last_links
    if cacheable and cached and cached[0] == key:
        return list(cached[1])
    if not target_stamp and not dst.is_dir():
        dst.mkdir(parents=True, exist_ok=True)
    linked = []
    for name, source, target in links:
        # A source symlink can become live or dangling without changing src.
        if cacheable:
            try:
                is_link = stat.S_ISLNK(os.lstat(source).st_mode)
            except FileNotFoundError:
                continue
            except OSError:
                cacheable = False
            else:
                cacheable = not is_link
        if not cacheable and not os.path.exists(source):
            continue
        try:
            link = os.readlink(target)
            # Windows readlink can return the substitution path with a device prefix.
            direct = link == source or (os.name == "nt" and Path(target).resolve() == Path(source).resolve())
        except OSError:
            direct = False
        if not direct:
            source, target = Path(source), Path(target)
            if target.exists() or target.is_symlink():
                target.rename(backup_path(target))
            target.symlink_to(source, target_is_directory=source.is_dir())
        linked.append(name)
    if cacheable and source_stamp == _directory_stamp(src) and target_stamp == _directory_stamp(dst):
        _last_links = key, tuple(linked)
    return linked


def sync_config(force=False, include_mcp=False):
    src, home, dst = _sync_paths()
    config, output, profile_path, links = _files(src, dst)
    try:
        with open(config, encoding="utf-8") as f:
            original = f.read()
    except FileNotFoundError:
        original = ""
    data, servers, text, trusted_count, _ = _evaluate(original, src, home, dst)
    linked = _sync_links(src, dst, links)
    changed = _sync_file(output, text)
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
        "trusted_projects": trusted_count,
    }


# Tool definitions are part of every prompt. Playwright alone adds about 5,900 tokens.
_PROFILES = {"coding": {"playwright"}, "browser": set()}


def _excluded():
    profile = os.getenv("NEUTRINO2_CODEX_PROFILE") or "coding"
    if profile not in _PROFILES:
        raise ValueError(f"NEUTRINO2_CODEX_PROFILE must be one of: {', '.join(_PROFILES)}")
    excluded = {"neutrino2-worker", "node_repl", "computer-use"} | _PROFILES[profile]
    excluded.update(x.strip() for x in os.getenv("NEUTRINO2_CODEX_EXCLUDED_MCPS", "").split(","))
    return excluded


def _evaluate(original, src, home, dst):
    data, checks = _parse(original)
    excluded = _excluded()
    servers = tuple(
        name for name, paths in checks.items()
        if name not in excluded and not any(map(_missing, paths))
    )
    projects = data.get("projects", {})
    aliases = frozenset()
    if projects:
        try:
            home_stat = home.stat()
        except OSError:
            aliases = frozenset(k for k in projects if Path(k).expanduser().resolve() == home)
        else:
            aliases = frozenset(_home_aliases(projects, home, home_stat))
    text, trusted_count = _render(original, str(src), str(dst), str(home), _port(), servers, aliases)
    return data, servers, text, trusted_count, aliases


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--include-mcp", action="store_true")
    args = parser.parse_args(argv)
    result = sync_config(args.force, args.include_mcp)
    if not args.quiet:
        print(json.dumps(result, indent=2))
    elif os.name == "posix" and os.getenv("NEUTRINO2_LAUNCH_KIT"):
        from .launch_receipt import write_receipt

        write_receipt()


if __name__ == "__main__":
    main()
