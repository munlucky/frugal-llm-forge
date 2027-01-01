"""Load only the selected backend."""

import os

NAMES = ("fermion", "llama_cpp", "openai_compat")


def get_backend(name=None):
    if not name:
        from ..profiles import selected

        name = os.getenv("FRUGAL_LLM_BACKEND") or selected().get("backend", "fermion")
    if name not in NAMES:
        raise ValueError(f"Unknown backend: {name}")
    return __import__(f"{__name__}.{name}", fromlist=[name])
