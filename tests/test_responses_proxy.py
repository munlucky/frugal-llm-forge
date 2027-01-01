import io
import json
from queue import LifoQueue
from unittest.mock import MagicMock

import pytest

from frugal_llm_forge import responses_proxy as proxy


def request():
    fn = {"type": "function", "name": "read", "parameters": {"type": "object"}}
    return {
        "tools": [{"type": "namespace", "name": "fs", "tools": [fn]}, {"type": "web_search"}],
        "input": [{"type": "function_call", "namespace": "fs", "name": "read"}],
        "tool_choice": {"type": "function", "namespace": "fs", "name": "read"},
    }


def test_rewrite_and_restore():
    body, mapping = proxy.rewrite_request_body(request())
    assert body["tools"] == [{"type": "function", "name": "fs__read", "parameters": {"type": "object"}}]
    assert body["tool_choice"] == {"type": "function", "name": "fs__read"}
    assert body["input"] == [{"type": "function_call", "name": "fs__read"}]
    assert proxy.restore_namespaces(body["input"], mapping) == request()["input"]


def handler(path):
    h = MagicMock(path=path)
    h.wfile = io.BytesIO()
    h.send_header = MagicMock()
    return h


def test_proxy_health():
    h = handler("/_proxy_health")
    proxy.ProxyHandler.do_GET(h)
    h.send_response.assert_called_once_with(200)
    assert json.loads(h.wfile.getvalue())["upstream"] == "http://127.0.0.1:8000"
    h._forward.assert_not_called()


@pytest.mark.parametrize("stream", [False, True])
def test_roundtrip(monkeypatch, stream):
    h = handler("/v1/responses?x=1")
    body = json.dumps(request()).encode()
    h.headers = {"Content-Length": str(len(body))}
    h.rfile = io.BytesIO(body)
    lifecycle = MagicMock(PORT=8000, MANAGED=True)
    lifecycle.BACKEND.name = "fermion"
    monkeypatch.setattr(proxy, "_lifecycle", lifecycle)
    connection = MagicMock()
    monkeypatch.setattr(proxy.http.client, "HTTPConnection", connection)
    resp = connection.return_value.getresponse.return_value
    resp.status = 200
    resp.getheader.return_value = "text/event-stream" if stream else "application/json"
    data = b'{"output":[{"type":"function_call","name":"fs__read"}]}'
    resp.read.return_value = data
    resp.readline.side_effect = [b"data: " + data + b"\n", b"\n", b"data: [DONE]\n", b""]
    proxy.ProxyHandler._forward(h, "POST")
    lifecycle.ensure_running.assert_called_once()
    lifecycle.touch_activity.assert_called_once()
    assert b"fs__read" in connection.return_value.request.call_args.kwargs["body"]
    result = h.wfile.getvalue()
    if stream:
        assert result.endswith(b"\n\ndata: [DONE]\n")
        result = result.splitlines()[0][6:]
    assert json.loads(result)["output"] == request()["input"]


@pytest.mark.parametrize(
    "error, attempts",
    [(TimeoutError("timed out"), 1), (ConnectionResetError("reset"), 2)],
)
def test_retry_skips_timeout(monkeypatch, error, attempts):
    monkeypatch.setattr(proxy, "_idle_connections", LifoQueue(maxsize=8))
    connection = MagicMock()
    connection.return_value.getresponse.side_effect = error
    monkeypatch.setattr(proxy.http.client, "HTTPConnection", connection)
    with pytest.raises(type(error)):
        proxy._exchange("POST", "/v1/responses", b"{}", {}, False)
    assert connection.return_value.request.call_count == attempts
    assert connection.return_value.close.call_count == attempts
