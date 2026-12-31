"""Shared paths and safe replacement of local configuration files."""

import os
import shutil
import stat
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

# Source checkouts expose adapters outside PYTHONPATH=src.
_source = Path(__file__).resolve().parents[1]
if _source.name == "src" and (_source.parent / "adapters/__init__.py").is_file():
    ADAPTERS = _source.parent / "adapters"
else:
    import neutrino2_adapters

    ADAPTERS = Path(neutrino2_adapters.__file__).parent


def backup_path(path):
    return path.with_name(path.name + datetime.now().strftime(".bak-%Y%m%d-%H%M%S-%f"))


def replace_file(path, text, *, backup=True, executable=False):
    content = text.encode()
    try:
        info = path.lstat()
    except FileNotFoundError:
        info = None
    if (info and stat.S_ISREG(info.st_mode) and info.st_size == len(content)
            and path.read_bytes() == content):
        if executable and not os.access(path, os.X_OK):
            path.chmod(0o755)
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    if backup and info is not None:
        shutil.copy2(path, backup_path(path), follow_symlinks=False)
    with NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        out.write(content)
    try:
        if executable:
            tmp.chmod(0o755)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return True
