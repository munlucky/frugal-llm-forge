"""Shared paths and safe replacement of local configuration files."""

import os
import shutil
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import neutrino2_adapters

ADAPTERS = Path(neutrino2_adapters.__file__).parent


def backup_path(path):
    return path.with_name(path.name + datetime.now().strftime(".bak-%Y%m%d-%H%M%S-%f"))


def replace_file(path, text, *, backup=True, executable=False):
    if path.is_file() and not path.is_symlink() and path.read_bytes() == text.encode():
        if executable and not os.access(path, os.X_OK):
            path.chmod(0o755)
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    if backup and (path.exists() or path.is_symlink()):
        shutil.copy2(path, backup_path(path), follow_symlinks=False)
    with NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        out.write(text.encode())
    try:
        if executable:
            tmp.chmod(0o755)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return True
