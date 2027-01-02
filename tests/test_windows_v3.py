"""Offline Windows wire checks. No backend or SDK server is started."""

import asyncio
import json
import os
import subprocess
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from frugal_llm_forge import mcp_catalog as catalog
from frugal_llm_forge import mcp_fast as fast
from frugal_llm_forge import mcp_server as worker


def frame(method, request_id=None, params=None):
    message = {"jsonrpc": "2.0", "method": method}
    if request_id is not None:
        message["id"] = request_id
    if params is not None:
        message["params"] = params
    return fast._encode(message)


def handshake():
    params = {
        "protocolVersion": next(iter(catalog.INITIALIZE)),
        "clientInfo": {"name": "probe", "version": "1"},
        "capabilities": {},
    }
    return frame("initialize", 0, params) + frame("notifications/initialized")


@pytest.mark.skipif(os.name != "nt", reason="Windows interpreter catalog")
def test_catalog_matches_offline_sdk_and_rejects_drift(monkeypatch):
    compatible = fast._compatible_catalog(worker, catalog)
    with patch.dict(vars(worker)):
        tools = asyncio.run(worker.mcp.list_tools())
    assert json.loads(compatible.LISTS["tools/list"])["tools"] == [
        tool.model_dump(mode="json", by_alias=True, exclude_none=True) for tool in tools
    ]
    with monkeypatch.context() as change:
        change.setattr(worker._TOOLS[0], "__doc__", "changed")
        assert fast._compatible_catalog(worker, catalog) is None
    monkeypatch.setattr(worker._TOOLS[0], "__defaults__", (42,))
    assert fast._compatible_catalog(worker, catalog) is None


def exercise(chunks):
    seen = []

    async def echo(value: "str"):
        return await worker._in_thread(lambda: seen.append(threading.get_ident()) or value)

    fake = SimpleNamespace(_TOOLS=[echo], _job=worker._job)
    session = fast._WindowsSession(fake, catalog, 10, 11)
    session.hand_over = Mock()
    output = bytearray()

    def short_write(fd, data):
        assert fd == 11
        output.extend(data[:7])
        return min(len(data), 7)

    with patch.object(fast.os, "read", side_effect=[*chunks, b""]), patch.object(
        fast.os, "write", short_write
    ), patch.object(asyncio, "to_thread", side_effect=AssertionError):
        session.serve()
    assert not hasattr(worker._job, "call")
    assert session.workers == 0
    return bytes(output), seen, session.hand_over


@pytest.mark.parametrize("sep", [b"\n", b"\r\n"])
def test_chunk_boundaries_and_inline_dispatch(sep):
    ids = [0, -1, "123", "한글😀", 'a\r\n"\\b']
    payload = handshake()
    for value in ids:
        payload += frame("tools/call", value, {"name": "echo", "arguments": {"value": str(value)}})
    payload += frame("ping", "last").rstrip(b"\n")
    payload = payload.replace(b"\n", sep)
    for size in [1, 2, 3, 7, 64, len(payload)]:
        output, seen, fallback = exercise([payload[i:i + size] for i in range(0, len(payload), size)])
        fallback.assert_not_called()
        assert output.endswith(b"\n") and b"\r" not in output
        replies = [json.loads(line) for line in output.splitlines()]
        assert [r["id"] for r in replies] == [0, *ids, "last"]
        assert [r["result"]["structuredContent"]["result"] for r in replies[1:-1]] == list(map(str, ids))
        assert seen == [threading.get_ident()] * len(ids)


@pytest.mark.parametrize("bad", [
    b"{\n", b"\xff\n", b"[]\n", b'{"id":NaN}\n',
    frame("ping", True), frame("ping", 2**53), frame("unknown", 17),
    b'{"jsonrpc":"2.0","id":"\\ud800","method":"ping"}\n',
])
def test_unsupported_frames_leave_unread_bytes_for_sdk(bad):
    tail = bad + frame("ping", "later")
    output, seen, fallback = exercise([handshake() + tail])
    fallback.assert_called_once_with(tail)
    assert not seen and len(output.splitlines()) == 1


def test_invalid_protocol_version_hands_over_without_reply():
    message = json.loads(handshake().splitlines()[0])
    message["params"]["protocolVersion"] = []
    bad = fast._encode(message)
    output, seen, fallback = exercise([bad])
    fallback.assert_called_once_with(bad)
    assert not seen and not output


@pytest.mark.skipif(os.name != "nt", reason="Windows CRT pipe descriptors")
def test_binary_descriptors_with_offline_worker():
    code = """
import sys
from frugal_llm_forge import mcp_fast, mcp_server
mcp_fast.serve(mcp_server)
assert 'mcp' not in sys.modules
"""
    payload = handshake() + frame("ping", "한글😀") + frame("tools/list", 2)
    result = subprocess.run(
        [sys.executable, "-B", "-c", code],
        input=payload.replace(b"\n", b"\r\n"), capture_output=True, timeout=10, check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert result.stdout.endswith(b"\n") and b"\r" not in result.stdout
    assert [json.loads(line)["id"] for line in result.stdout.splitlines()] == [0, "한글😀", 2]


@pytest.mark.skipif(os.name != "nt", reason="Windows CRT pipe descriptors")
def test_sdk_handoff_replays_handshake_once_and_preserves_tail():
    code = """
import sys
from types import SimpleNamespace
from frugal_llm_forge import mcp_fast, mcp_server

def replay(transport):
    assert transport == 'stdio'
    lines = sys.stdin.buffer.readlines()
    assert len(lines) == 4 and lines[2] == b'{\\r\\n'
    sys.stdout.buffer.write(b'skipped initialize reply\\n' + lines[3])

mcp_server.mcp = SimpleNamespace(run=replay)
mcp_fast.serve(mcp_server)
"""
    tail = frame("ping", "later")
    result = subprocess.run(
        [sys.executable, "-B", "-c", code],
        input=handshake() + b"{\r\n" + tail, capture_output=True, timeout=10, check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    first, rest = result.stdout.split(b"\n", 1)
    assert json.loads(first)["id"] == 0
    assert rest == tail
