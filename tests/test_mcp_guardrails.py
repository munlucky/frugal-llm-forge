import asyncio
import threading
from unittest.mock import MagicMock

import pytest

from frugal_llm_forge import mcp_server as worker


def test_public_tools():
    assert {t.name for t in asyncio.run(worker.mcp.list_tools())} == {
        "frugal_health",
        "frugal_analyze_files",
        "frugal_review_diff",
        "frugal_draft_patch",
        "frugal_ask",
    }


@pytest.mark.parametrize("path", [".env.local", ".SSH/config", "id_rsa", "token.pem", "credentials.json"])
def test_sensitive(tmp_path, path):
    assert "DENIED" in worker._validate_path(str(tmp_path / path))[1]


def test_read_coverage(tmp_path):
    path = tmp_path / "source"
    path.write_text("abcde")
    paths = [str(path), str(tmp_path.parent), str(tmp_path / ".env")]
    text, warnings, truncated, skipped = worker._read_files_bundle(paths, 3, 1024, str(tmp_path))
    assert "1: abc" in text and "abcde" not in text
    assert truncated and skipped == paths[1:]
    footer = worker._format_coverage_footer(truncated, skipped, warnings)
    assert "[Coverage Notice]" in footer and "outside workspace_root" in footer


@pytest.mark.parametrize(
    "args",
    [
        {"mode": "range", "base_ref": "--output=bad"},
        {"mode": "range", "head_ref": "a b"},
        {"pathspecs": ["--ext-diff"]},
        {"mode": "unknown"},
    ],
)
def test_git_input(tmp_path, args, monkeypatch):
    monkeypatch.setattr(worker, "_run_git_diff_bounded", lambda *_: pytest.fail("unexpected git diff"))
    assert asyncio.run(worker.frugal_review_diff(str(tmp_path), **args)).startswith("ERROR:")


def test_request(monkeypatch, tmp_path):
    monkeypatch.setattr(worker, "LOCK_PATH", tmp_path / "lock")
    monkeypatch.setattr(worker, "FRUGAL_LLM_BASE_URL", "http://127.0.0.1:8000/v1")
    lifecycle = MagicMock(PORT=8000, MANAGED=True)
    lifecycle.BACKEND.name = "fermion"
    monkeypatch.setattr(worker, "_lifecycle", lifecycle)
    client = MagicMock()
    monkeypatch.setattr(worker.httpx, "Client", client)
    post = client.return_value.__enter__.return_value.post
    post.return_value.json.return_value = {"choices": [{"message": {"content": "answer"}}]}
    answer = worker._call_frugal_sync([], max_tokens=99999)
    lifecycle.ensure_running.assert_called_once()
    assert answer.startswith("answer")
    payload = post.call_args.kwargs["json"]
    assert payload["max_tokens"] == 16384
    assert payload["temperature"] == 0 and payload["reasoning_effort"] == "low"
    assert payload["thinking_budget"] == worker.LOW_THINKING_TOKENS
    worker._call_frugal_sync([], reasoning_effort="medium")
    assert "thinking_budget" not in post.call_args.kwargs["json"]


def test_session_history(monkeypatch):
    monkeypatch.setattr(worker, "_SESSIONS", {})
    invoke = MagicMock(return_value="answer\n\n---\n[frugal-llm-worker metadata]")
    monkeypatch.setattr(worker, "_call_frugal_sync", invoke)
    for prompt in ("first", "second"):
        asyncio.run(worker.frugal_ask(prompt=prompt, session_id="demo"))
    messages = invoke.call_args.args[0]
    assert [item["content"] for item in messages[-3:]] == ["first", "answer", "second"]


@pytest.mark.parametrize(
    "error, attempts",
    [(TimeoutError("timed out"), 1), (ConnectionResetError("reset"), 2)],
)
def test_retry_skips_timeout(monkeypatch, tmp_path, error, attempts):
    monkeypatch.setattr(worker, "LOCK_PATH", tmp_path / "lock")
    monkeypatch.setattr(worker, "FRUGAL_LLM_BASE_URL", "http://127.0.0.1:8000/v1")
    monkeypatch.setattr(worker, "_clients", threading.local())
    monkeypatch.setattr(worker, "_lifecycle", MagicMock())
    monkeypatch.setattr(worker, "getproxies_environment", dict)
    connection = MagicMock()
    connection.return_value.getresponse.side_effect = error
    monkeypatch.setattr(worker.http.client, "HTTPConnection", connection)
    assert worker._call_frugal_sync([]).startswith("ERROR: Backend request failed")
    assert connection.return_value.request.call_count == attempts
    assert connection.return_value.close.call_count == attempts


def test_httpx_timeout_is_not_retried(monkeypatch):
    monkeypatch.setattr(worker, "_clients", threading.local())
    monkeypatch.setattr(worker.httpx, "Client", MagicMock())
    operation = MagicMock(side_effect=worker.httpx.ReadTimeout("timed out"))
    with pytest.raises(worker.httpx.ReadTimeout):
        worker._client_request(operation, 1, False)
    operation.assert_called_once()
