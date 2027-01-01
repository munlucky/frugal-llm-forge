"""Defer imports that a short-lived process may never need."""

import os
import sys


class Lazy:
    """Stand-in for a module. Reads, writes and patches all reach the real module."""

    __slots__ = ("_name",)

    def __init__(self, name):
        object.__setattr__(self, "_name", name)

    def _load(self):
        name = object.__getattribute__(self, "_name")
        if name not in sys.modules:
            __import__(name)
        return sys.modules[name]

    def __getattr__(self, attr):
        module = self._load()
        try:
            return getattr(module, attr)
        except AttributeError:
            # Packages expose submodules such as http.client only after import.
            child = f"{module.__name__}.{attr}"
            if attr.startswith("_") or not hasattr(module, "__path__"):
                raise
            try:
                __import__(child)
            except ModuleNotFoundError as exc:
                if exc.name != child:
                    raise
            return getattr(module, attr)

    def __setattr__(self, attr, value):
        setattr(self._load(), attr, value)

    def __delattr__(self, attr):
        delattr(self._load(), attr)


def gettempdir():
    """Return tempfile.gettempdir() without its imports when the answer is evident."""
    if os.name == "posix" and "tempfile" not in sys.modules:
        chosen = next(filter(None, map(os.getenv, ("TMPDIR", "TEMP", "TMP"))), "/tmp")
        if os.path.isdir(chosen) and os.access(chosen, os.W_OK | os.X_OK):
            return os.path.abspath(chosen)
    import tempfile

    return tempfile.gettempdir()


def which(name):
    folders = os.environ.get("PATH", "").split(os.pathsep)
    if os.name != "posix" or "" in folders:
        import shutil

        return shutil.which(name)
    for folder in folders:
        path = os.path.join(folder, name)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None
