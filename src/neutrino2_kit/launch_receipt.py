"""Record what a completed sync depended on, so the launcher can prove it is still current.

A receipt is a list of observations (environment, link targets, file contents, existence,
aliases of $HOME). launch-check.pl repeats every observation on each launch. A sync is a
pure function of them, so if all hold, running it again would change nothing. Anything
that cannot be expressed as an exact observation gets no receipt and a full sync per launch.
"""

import errno
import io
import os
import sys
import time
from pathlib import Path

import tomlkit

from . import lifecycle, sync_config
from .files import ADAPTERS

NAME = ".launch-receipt"
MAGIC = "neutrino2-launch-1"
ENVIRONMENT = (
    "HOME", "PRIMARY_CODEX_HOME", "NEUTRINO2_CODEX_HOME", "NEUTRINO2_CODEX_EXCLUDED_MCPS",
    "NEUTRINO2_CODEX_PROFILE",
    "NEUTRINO2_PROXY_PORT", "NEUTRINO2_PORT", "TMPDIR", "TEMP", "TMP", "PYTHONHOME",
)
# Perl compares whole seconds. A file changed this recently could change again unnoticed.
RACY_SECONDS = 2


class Unprovable(Exception):
    pass


def _require(condition):
    if not condition:
        raise Unprovable


class _Facts:
    def __init__(self):
        self.rows = []

    def add(self, kind, path, value=""):
        self.rows.append((kind, path, value))

    def env(self, name):
        value = os.environ.get(name)
        self.add("U" if value is None else "V", name, value or "")

    def resolve(self, path):
        """Resolve a path as realpath does, recording every link and non-link consulted."""
        _require(path.startswith("/"))
        todo, current, hops = path.split("/")[::-1], "/", 0
        while todo:
            part = todo.pop()
            if part in ("", "."):
                continue
            if part == "..":
                current = os.path.dirname(current)
                continue
            step = os.path.join(current, part)
            try:
                target = os.readlink(step)
            except OSError as exc:
                _require(exc.errno in (errno.EINVAL, errno.ENOENT, errno.ENOTDIR))
                self.add("N", step)
                current = step
                continue
            hops += 1
            _require(hops < 40)
            self.add("L", step, target)
            todo.extend(target.split("/")[::-1])
            if target.startswith("/"):
                current = "/"
        return current

    def exists(self, path):
        try:
            os.stat(path)
        except (FileNotFoundError, NotADirectoryError):
            self.add("M", path)
            return False
        self.add("E", path)
        return True

    def stamp(self, path):
        info = os.stat(path)
        _require(max(info.st_mtime, info.st_ctime) < time.time() - RACY_SECONDS)
        self.add("I", path, f"{info.st_ino} {info.st_size} {int(info.st_mtime)} {int(info.st_ctime)}")

    def command(self, name):
        """Record which file the shell would run for a command name."""
        if "/" in name:
            _require(name.startswith("/"))
            self.stamp(name)
            return name
        self.env("PATH")
        for folder in os.environ["PATH"].split(":"):
            _require(folder.startswith("/"))
            path = os.path.join(folder, name)
            if self.exists(path):
                _require(os.path.isfile(path) and os.access(path, os.X_OK))
                self.stamp(path)
                return path
        raise Unprovable


def _is_python(path):
    # The launcher asks this interpreter about health. Do not answer for a stand-in.
    if os.path.samefile(path, sys.executable):
        return True
    real = os.path.realpath(path)
    with open(real, "rb") as f:
        return os.path.basename(real).startswith("python") and f.read(2) != b"#!"


def _collect():
    facts = _Facts()
    for name in ENVIRONMENT:
        facts.env(name)
    # A kit wrapper may extend PYTHONPATH. Record the launcher's own value.
    facts.add("P", "PYTHONPATH", os.environ.get("NEUTRINO2_LAUNCH_PYTHONPATH", ""))
    kit, python = os.environ["NEUTRINO2_LAUNCH_KIT"], os.environ["NEUTRINO2_LAUNCH_PYTHON"]
    facts.add("K", kit, python)
    facts.command(kit)
    _require(_is_python(facts.command(python)))
    package = os.path.dirname(os.path.abspath(__file__))
    for name in sorted(os.listdir(package)):
        if name.endswith(".py"):
            facts.stamp(os.path.join(package, name))
    facts.stamp(tomlkit.__file__)
    facts.stamp(str(ADAPTERS / "codex-isolated/codex-models.json"))

    src, home, dst = sync_config._sync_paths()
    for raw, resolved in (
        (os.getenv("PRIMARY_CODEX_HOME", "~/.codex"), src),
        ("~", home),
        (os.getenv("NEUTRINO2_CODEX_HOME", "~/.fermion/codex-home"), dst),
    ):
        _require(facts.resolve(os.path.expanduser(raw)) == str(resolved))
    config, output, profile, links = sync_config._files(src, dst)
    try:
        with open(config, "rb") as f:
            source = f.read()
        facts.add("C", config, source)
    except FileNotFoundError:
        source = b""
        _require(not facts.exists(config))
    original = io.TextIOWrapper(io.BytesIO(source), encoding="utf-8").read()
    # Derive the expected output from exactly the bytes recorded above.
    data, servers, text, _, aliases = sync_config._evaluate(original, src, home, dst)
    facts.add("O", str(output), text.encode())
    _require(facts.exists(str(profile)))
    for _, link_source, target in links:
        if facts.exists(link_source):
            facts.add("L", target, link_source)

    _, checks = sync_config._parse(original)
    excluded = sync_config._excluded()
    available = []
    for name, paths in checks.items():
        if name in excluded:
            continue
        found = True
        for path in paths:
            if not path.startswith("/") or path.endswith(("/", "/.")):
                path = str(Path(path).expanduser())
                _require(path.startswith("/"))
            found &= facts.exists(path)
        if found:
            available.append(name)
    _require(tuple(available) == tuple(servers))

    home_stat = os.stat(home)
    facts.add("D", str(home))
    same = set()
    for path in data.get("projects", {}):
        _require(path == "~" or path.startswith(("/", "~/")))
        _require(".." not in path)
        expanded = os.path.expanduser(path)
        try:
            alias = os.path.samestat(os.stat(expanded), home_stat)
        except (FileNotFoundError, NotADirectoryError):
            alias = False
        if alias:
            same.add(path)
        facts.add("A" if alias else "H", expanded)
    _require(same == set(aliases))
    facts.add("T", str(lifecycle.LAST_USED_FILE))
    return dst, facts.rows


def write_receipt():
    """Best effort: without a receipt the next launch simply runs a full sync."""
    try:
        dst, rows = _collect()
        fields = [v if isinstance(v, bytes) else os.fsencode(v) for row in rows for v in row]
        _require(not any(b"\0" in v for v in fields))
        body = b"\0".join(fields)
        # Two copies expose truncation and corruption.
        data = f"{MAGIC} {len(body)}\n".encode() + body + body
        temporary = dst / f"{NAME}.{os.getpid()}"
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with open(fd, "wb") as f:
                f.write(data)
            os.replace(temporary, dst / NAME)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    except (Unprovable, OSError, ValueError, RuntimeError, KeyError):
        pass
