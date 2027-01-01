from contextlib import nullcontext
from itertools import product
from unittest.mock import MagicMock

from frugal_llm_forge import mcp_server as worker


def test_thinking_override_is_local_and_opt_in(monkeypatch):
    lifecycle = MagicMock()
    client = MagicMock()
    client.post.return_value.json.return_value = {"choices": [{"message": {"content": "ok"}}]}
    monkeypatch.setattr(worker, "_lifecycle", lifecycle)
    monkeypatch.setattr(worker, "_cross_process_gpu_lock", nullcontext)
    monkeypatch.setattr(worker, "_client_request", lambda operation, *_: operation(client))
    messages = [{"role": "user", "content": "안녕하세요"}]
    for backend, local, enabled, effort in product(
        ("llama_cpp", "openai_compat", "fermion"),
        (False, True),
        (None, False, True),
        ("none", "OFF", "false", "low", "medium", "high", "xhigh", "unknown"),
    ):
        lifecycle.BACKEND.name = backend
        lifecycle.inference = {} if enabled is None else {"disableThinkingForNone": enabled}
        monkeypatch.setattr(worker, "_uses_local_server", lambda local=local: local)
        assert worker._call_frugal_sync(messages, effort).startswith("ok")
        payload = client.post.call_args.kwargs["json"]
        assert payload["messages"] == [{"role": "user", "content": "안녕하세요"}]
        assert ("reasoning_effort" in payload) == (backend == "fermion")
        if (backend, local, enabled) == ("llama_cpp", True, True) and effort in ("none", "OFF", "false"):
            assert payload["chat_template_kwargs"] == {"enable_thinking": False}
        else:
            assert "chat_template_kwargs" not in payload
