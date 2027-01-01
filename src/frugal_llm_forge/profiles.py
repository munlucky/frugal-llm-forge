"""Hardware/model registry. The default startup path never scans the catalog."""

import os
from pathlib import Path


def registry():
    source = Path(__file__).resolve().parents[1]
    if source.name == "src" and (source.parent / "profiles").is_dir():
        return source.parent / "profiles"
    import frugal_profiles

    return Path(frugal_profiles.__file__).parent


def list_profiles():
    root = registry()
    return sorted(p.relative_to(root).with_suffix("").as_posix() for p in root.glob("*/*.json"))


def load_profile(identifier):
    import json

    from .backends import NAMES

    path = Path(identifier).expanduser()
    if not path.is_file():
        if identifier not in list_profiles():
            raise ValueError(f"Unknown profile: {identifier}")
        path = registry() / (identifier + ".json")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schemaVersion") != 2 or data.get("backend") not in NAMES:
        raise ValueError(f"Unsupported profile: {identifier}")
    return data


def selected():
    value = os.getenv("FRUGAL_LLM_PROFILE")
    return load_profile(value) if value else {}
