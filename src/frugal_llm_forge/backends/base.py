"""Common interface for backend modules."""

import os
from typing import Protocol

from ..lazy import which


class Backend(Protocol):
    name: str
    binary_env: str | None
    default_port: int

    def build_serve_command(self, profile: dict, host: str, port: int) -> list[str]: ...
    def parse_health(self, payload: object) -> dict | None: ...
    def doctor_check(self) -> bool: ...


def binary(env, default):
    return os.path.expanduser(os.getenv(env) or which(default) or default)


def parse_health(payload):
    return payload if isinstance(payload, dict) and payload.get("status") == "ok" else None
