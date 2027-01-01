import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from frugal_llm_forge.backends import get_backend
from frugal_llm_forge.profiles import list_profiles, load_profile

MAC = "apple-m4pro-24gb/neutrino-2-fermion"
WIN = "win-rtx2070-8gb-ram64gb/"
QWEN = WIN + "qwen4-35b-a3b-llamacpp"


def test_registry(tmp_path):
    ids = list_profiles()
    assert {MAC, MAC + "-external", WIN + "neutrino-2-fermion", QWEN} <= set(ids)
    for name in ids:
        profile = load_profile(name)
        assert profile["id"] == name and profile["schemaVersion"] == 2
        assert profile["hardware"] and profile["benchmarks"]
    file = tmp_path / "profile.json"
    file.write_text(json.dumps(profile))
    assert load_profile(file) == profile
    with pytest.raises(ValueError):
        load_profile("missing")


def test_fermion(monkeypatch):
    monkeypatch.setenv("FERMION_BIN", "test-fermion")
    backend = get_backend("fermion")
    cmd = backend.build_serve_command(load_profile(MAC), "localhost", 8441)
    assert cmd[:9] == [
        "test-fermion",
        "serve",
        "neutrino-2",
        "--host",
        "localhost",
        "--port",
        "8441",
        "--ctx",
        "131k",
    ]
    assert "--ctx" not in backend.build_serve_command(
        load_profile(WIN + "neutrino-2-fermion"), "localhost", 8000
    )
    assert backend.parse_health({"status": "ok", "model": "neutrino-2"})
    assert not backend.parse_health({"status": "ok", "model": "wrong"})


def test_llama(monkeypatch):
    monkeypatch.setenv("FRUGAL_LLM_PROFILE", QWEN)
    monkeypatch.setenv("LLAMA_SERVER_BIN", "test-llama")
    monkeypatch.setenv("FRUGAL_LLM_GGUF", "model dir/test.gguf")
    backend = get_backend()
    profile = load_profile(QWEN)
    cmd = backend.build_serve_command(profile, "localhost", 8080)
    assert cmd[:9] == [
        "test-llama",
        "-m",
        "model dir/test.gguf",
        "--host",
        "localhost",
        "--port",
        "8080",
        "--alias",
        "qwen4-35b-a3b",
    ]
    assert (
        cmd[9:]
        == ["-ngl", "99", "-cmoe", "--moe-cache-fit", "--spec-type", "draft-mtp", "--spec-draft-n-max", "2", "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0", "-c", "32768", "-np", "1", "-b", "2048", "-ub", "1024", "-t", "8", "-tb", "16"]
    )
    profile["lifecycle"]["args"] = ["--n-cpu-moe", "4"]
    assert backend.build_serve_command(profile, "localhost", 8080)[-2:] == ["--n-cpu-moe", "4"]
    assert backend.parse_health({"status": "ok"})
    assert not backend.parse_health({"status": "loading"})


def test_external():
    backend = get_backend("openai_compat")
    assert backend.parse_health({"data": []})
    assert not backend.parse_health({"error": "unavailable"})
    with pytest.raises(ValueError):
        backend.build_serve_command({}, "localhost", 80)


def test_profile_start_external(tmp_path):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == "/v1/models"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"data": [{"id":"test"}]}')

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/v1"
        profile = tmp_path / "external.json"
        profile.write_text(
            json.dumps(
                {
                    "schemaVersion": 2,
                    "backend": "openai_compat",
                    "inference": {"baseUrl": url, "model": "test"},
                }
            )
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = subprocess.check_output(
                [sys.executable, "-m", "frugal_llm_forge.cli", "serve", "start", "--profile", str(profile)],
                env=dict(os.environ, NO_PROXY="127.0.0.1"),
                timeout=10,
            )
            assert json.loads(result)["status"] == "ready"
        finally:
            server.shutdown()
            thread.join()
