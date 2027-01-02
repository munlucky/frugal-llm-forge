"""The startup shortcuts must be indistinguishable from the full paths they replace."""

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import MagicMock

import pytest

from frugal_llm_forge import mcp_catalog, mcp_fast
from frugal_llm_forge import mcp_server as worker
from frugal_llm_forge.files import ADAPTERS

posix = pytest.mark.skipif(os.name == "nt", reason="POSIX shortcut")
SDK = "from frugal_llm_forge import mcp_server; mcp_server.mcp.run('stdio')"
FAST = "import sys; from frugal_llm_forge.cli import main; main(['mcp']); print('mcp' in sys.modules, file=sys.stderr)"
HELLO = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "x", "version": "1"}}
COMMON = [("ping", {})] + [(name, {}) for name in mcp_fast._LISTS] + [
    ("tools/call", {"name": "frugal_analyze_files", "arguments": {"paths": ["/nope"], "task": "t"}}),
]
RARE = [
    ("tools/call", {"name": "frugal_ask", "arguments": {"prompt": 5}}),
    ("tools/call", {"name": "nope", "arguments": {}}),
    ("no/such", {}),
]


def session(code, calls):
    process = subprocess.Popen(
        [sys.executable, "-c", code], stdin=-1, stdout=-1, stderr=-1, text=True, encoding="utf-8"
    )
    replies = []
    for number, (method, params) in enumerate([("initialize", HELLO), *calls]):
        request = {"jsonrpc": "2.0", "id": number, "method": method, "params": params}
        process.stdin.write(json.dumps(request) + "\n")
        if not number:
            process.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        process.stdin.flush()
        replies.append(json.loads(process.stdout.readline()))
    return replies, process.communicate(timeout=20)[1]


@pytest.mark.skipif(sys.version_info >= (3, 13), reason="docstrings are stored differently")
def test_catalog_is_current():
    message = "Run `python -m frugal_llm_forge.mcp_fast` and commit mcp_catalog.py"
    assert mcp_catalog.SIGNATURE == mcp_fast.signature(worker), message
    assert mcp_fast._installed(mcp_catalog.VERSIONS), message


def test_mcp_matches_sdk():
    expected, _ = session(SDK, COMMON + RARE)
    common, log = session(FAST, COMMON)
    assert common == expected[: len(common)]
    if os.name == "nt" or sys.version_info < (3, 13):
        assert log.split()[-1] == "False"  # The SDK was never imported.
    assert session(FAST, COMMON + RARE)[0] == expected


@pytest.mark.parametrize("error, posts", [(TimeoutError("slow"), 1), (ConnectionResetError("reset"), 2)])
def test_warm_prefix_failure(monkeypatch, error, posts):
    """A timed out warm-up must not be followed by the completion. Other failures are ignored."""
    monkeypatch.setattr(worker, "FRUGAL_LLM_BASE_URL", "http://127.0.0.1:8000/v1")
    monkeypatch.setattr(worker, "_WARM_ATTEMPTS", set())
    client = worker._LocalClient("127.0.0.1:8000", 1)
    connect = MagicMock(side_effect=error)
    monkeypatch.setattr(worker.socket, "create_connection", connect)
    payload = {"model": "m", "messages": [{"role": "system", "content": "x" * 5000}]}

    def complete():
        worker._warm_prefix(client, payload, {})
        client.post("http://127.0.0.1:8000/v1/chat/completions", json=payload, headers={})

    with pytest.raises((worker._LocalError, worker.httpx.RequestError)):
        complete()
    assert connect.call_count == posts


class Health(BaseHTTPRequestHandler):
    body = b""

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *args):
        pass


@pytest.fixture
def launch(tmp_path, monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Health)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(Health, "body", b'{"status": "ok", "model": "neutrino-2"}')
    home = (tmp_path / "home").resolve()
    (home / ".codex").mkdir(parents=True)
    (home / "work").mkdir()
    (tmp_path / "tmp").mkdir()
    kit = tmp_path / "kit"
    kit.write_text(
        f'#!/bin/sh\necho "$@" >> "$HOME/actions"\nexec "{sys.executable}" -m frugal_llm_forge.cli "$@"\n'
    )
    codex = tmp_path / "codex"
    codex.write_text('#!/bin/sh\necho "$@"\n')
    for tool in (kit, codex):
        tool.chmod(0o755)
    port = str(server.server_port)
    for name, value in {
        "HOME": home, "TMPDIR": tmp_path / "tmp", "PRIMARY_CODEX_HOME": home / ".codex",
        "FRUGAL_CODEX_HOME": home / "isolated", "FRUGAL_LLM_HEALTH_URL": f"http://127.0.0.1:{port}/health",
        "FRUGAL_LLM_PORT": port, "FRUGAL_LLM_PROXY_PORT": port, "FRUGAL_LLM_KIT": kit,
        "FRUGAL_LLM_PYTHON": sys.executable, "CODEX_BIN": codex, "FERMION_BIN": "/nonexistent",
    }.items():
        monkeypatch.setenv(name, str(value))

    def run():
        (home / "actions").write_text("")
        script = ADAPTERS / "codex-isolated/codex-frugal"
        result = subprocess.run(["sh", str(script), "a b"], capture_output=True, text=True, check=False)
        return result.returncode, (home / "actions").read_text().splitlines()

    yield home, run
    server.shutdown()
    server.server_close()


@posix
@pytest.mark.skipif(not os.access("/usr/bin/perl", os.X_OK), reason="needs perl")
def test_launch_receipt(launch):
    home, run = launch
    config, output, project = home / ".codex/config.toml", home / "isolated/config.toml", home / "work"
    text = f'personality = "alpha"\n[projects."{project}"]\ntrust_level = "trusted"\n'
    config.write_text(text)
    time.sleep(3.1)  # Tools changed within the last two seconds get no receipt.
    assert run() == (0, ["sync --quiet"])
    receipt = home / "isolated/.launch-receipt"
    assert receipt.stat().st_mode & 0o777 == 0o600
    assert run() == (0, [])

    info = config.stat()
    config.write_text(text.replace("alpha", "gamma"))
    os.utime(config, ns=(info.st_atime_ns, info.st_mtime_ns))
    assert run() == (0, ["sync --quiet"]) and "gamma" in output.read_text()
    assert run() == (0, [])

    output.write_text("tampered")
    assert run() == (0, ["sync --quiet"]) and "gamma" in output.read_text()

    project.rmdir()
    project.symlink_to(home)  # An alias of $HOME must never stay trusted.
    assert run() == (0, ["sync --quiet"]) and '"trusted"' not in output.read_text()

    receipt.write_bytes(receipt.read_bytes()[:-1])
    assert run() == (0, ["sync --quiet"])


@posix
@pytest.mark.parametrize("body", [
    b'{"status": "ok", "model": "z", "n": {"model": "neutrino-2"}}',
    b'{"status": "ok", "model": "z", "n": "\\"model\\": \\"neutrino-2\\""}',
    b'{"status": "loading", "model": "neutrino-2"}',
])
def test_launch_refuses_foreign(launch, monkeypatch, body):
    _, run = launch
    assert run()[0] == 0
    monkeypatch.setattr(Health, "body", body)
    assert run()[0] == 69
