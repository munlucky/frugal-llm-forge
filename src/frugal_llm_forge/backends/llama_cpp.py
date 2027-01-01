import os

from .base import binary, parse_health, which

__all__ = ["build_serve_command", "doctor_check", "parse_health"]
name = "llama_cpp"
binary_env = "LLAMA_SERVER_BIN"
default_port = 8080


def executable():
    return binary(binary_env, "llama-server")


def doctor_check():
    return bool(which(executable()))


def build_serve_command(profile, host, port):
    path = os.getenv("FRUGAL_LLM_GGUF") or profile.get("modelInfo", {}).get("path")
    if not path:
        raise ValueError("Set FRUGAL_LLM_GGUF or modelInfo.path")
    alias = os.getenv("FRUGAL_LLM_MODEL") or profile.get("inference", {}).get("model", "local")
    return [
        executable(),
        "-m",
        os.path.expanduser(path),
        "--host",
        host,
        "--port",
        str(port),
        "--alias",
        alias,
        *profile.get("lifecycle", {}).get("args", []),
    ]
