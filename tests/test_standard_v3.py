import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from itertools import permutations
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx

from frugal_llm_forge import brief, focus
from frugal_llm_forge import mcp_server as worker


class StandardTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(worker._lifecycle, "BACKEND", SimpleNamespace(name="llama_cpp")))
        self.enterContext(patch.object(worker._lifecycle, "inference", {"disableThinkingForNone": True}))
        self.enterContext(patch.object(worker._lifecycle, "ensure_running", return_value={}))
        self.enterContext(patch.object(worker._lifecycle, "touch_activity"))
        self.enterContext(patch.object(worker, "_cross_process_gpu_lock", return_value=nullcontext()))
        self.enterContext(patch.object(worker, "_uses_local_server", return_value=True))
        self.enterContext(patch.object(worker, "FRUGAL_LLM_BASE_URL", f"http://localhost:{worker._lifecycle.PORT}/v1"))
        self.enterContext(patch.object(worker, "FRUGAL_LLM_API_KEY", "test"))

    def test_roles_across_thresholds_and_session_history(self):
        client = MagicMock()
        client.post.return_value.json.return_value = {"choices": [{"message": {"content": "ok"}}]}
        self.enterContext(patch.object(worker, "_client_request", lambda fn, *_: fn(client)))
        self.enterContext(patch.object(worker, "_without_pins", side_effect=AssertionError))
        for threshold in (worker._MIN_PREFIX_CHARS, worker._MAX_PREFIX_CHARS):
            for size in range(threshold - 1, threshold + 2):
                messages = worker._bundle_messages("system", "Source Files", "", "question")
                messages[1]["content"] = messages[1]["content"].ljust(size, "x")
                worker._call_frugal_sync(messages, "none")
                data = client.post.call_args.kwargs["json"]
                self.assertTrue(data["cache_prompt"])
                self.assertFalse(data["chat_template_kwargs"]["enable_thinking"])
                self.assertEqual(data["messages"], [messages[0], {"role": "user",
                    "content": messages[1]["content"] + "\n\nquestion"}])
        history = [{"role": role, "content": "x"} for role in ("user", "assistant", "user")]
        self.assertIs(history, worker._llama_messages(history))

    def test_canonical_render_preserves_exact_lines(self):
        for count in (0, 1, 10, 100):
            sources = [
                ("z.py", "\n" * count + "@wrapped\nasync def run_it():\n    return leaf_fn()\n"),
                ("a.py", "def leaf_fn():\n    return 2\n"),
            ]
            for ordered in permutations(sources):
                excerpt, _ = focus.select("run_it()", ordered)
                self.assertEqual(excerpt, "=== FILE: a.py === [EXCERPT]\n1: def leaf_fn():\n2:     return 2\n"
                                 f"=== FILE: z.py === [EXCERPT]\n{count+1}: @wrapped\n"
                                 f"{count+2}: async def run_it():\n{count+3}:     return leaf_fn()")
                self.assertEqual(focus.exact_functions("run_it()", ordered),
                                 [(ordered.index(sources[0])+1, count+1, count+3)])

    def test_digest_and_path_both_matter(self):
        text = "def one_fn(): return 1\n"
        first = focus._parsed_file("one.py", text)
        self.assertIs(first, focus._parsed_file("one.py", text))
        self.assertIsNot(first, focus._parsed_file("two.py", text))
        self.assertIsNot(first, focus._parsed_file("one.py", text.replace("1", "2")))
        with self.assertRaises(ValueError):
            focus.exact_functions("one_fn()", [("one.py", text), ("two.py", text)])
        self.assertIsNone(focus.select("one_fn()", [("one.py", "def one_fn(")]))
        self.assertIsNone(focus.select("review one_fn()", [("one.py", text)]))

    def test_raw_sources_preserve_trailing_newlines(self):
        raw = "def one_fn(): return 1\n\n"
        self.enterContext(patch.object(worker, "_quick_block", return_value=None))
        self.enterContext(patch.object(worker, "_inspect_path", return_value=("one.py", None, False)))
        read = self.enterContext(patch.object(worker, "_read_file_bounded", return_value=(raw, False)))
        sources = []
        result = worker._read_files_bundle(["one.py"], 100, 5000, sources=sources)
        read.assert_called_once()
        self.assertEqual(sources, [("one.py", raw)])
        self.assertEqual(result, ("=== FILE: one.py ===\n1: def one_fn(): return 1\n2: ", [], [], []))
        self.assertEqual(worker._small_block("one.py", raw.encode(), 0)[2], raw)

    def test_client_reuse_across_worker_threads_and_timeout_eviction(self):
        self.enterContext(patch.object(worker, "_llama_clients", SimpleNamespace()))
        self.enterContext(patch.object(worker, "_stock_httpx", return_value=False))
        self.enterContext(patch.object(worker, "getproxies_environment", return_value={}))
        factory = self.enterContext(patch.object(httpx, "Client"))
        def request():
            return worker._client_request(lambda client: client, 5, True)
        with ThreadPoolExecutor(1) as a, ThreadPoolExecutor(1) as b:
            self.assertIs(a.submit(request).result(), b.submit(request).result())
        self.assertEqual(factory.call_count, 1)
        op = MagicMock(side_effect=httpx.ReadTimeout("timeout"))
        with self.assertRaises(httpx.ReadTimeout):
            worker._client_request(op, 5, True)
        op.assert_called_once()
        request()
        self.assertEqual(factory.call_count, 2)

    def test_brief_reuses_without_cookies_or_auto_wake(self):
        self.enterContext(patch.object(brief, "_client", None))
        self.enterContext(patch.object(brief, "_client_key", None))
        factory = self.enterContext(patch.object(httpx, "Client"))
        stream = factory.return_value.stream
        stream.return_value.__enter__.return_value.iter_bytes.return_value = [
            json.dumps({"choices": [{"message": {"content": "[1]"}}]}).encode()]
        for flag in (True, False):
            worker._lifecycle.inference["disableThinkingForNone"] = flag
            self.assertEqual(brief._propose("prompt"), "[1]")
            data = stream.call_args.kwargs["json"]
            self.assertEqual("chat_template_kwargs" in data, flag)
            if flag:
                self.assertIs(data["chat_template_kwargs"]["enable_thinking"], False)
            self.assertTrue(data["cache_prompt"])
        factory.assert_called_once_with(trust_env=False, timeout=30)
        self.assertEqual(factory.return_value.cookies.clear.call_count, 2)
        worker._lifecycle.ensure_running.assert_not_called()
