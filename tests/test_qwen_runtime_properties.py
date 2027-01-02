"""Bounded command, hidden startup and inference policy checks (seed 13876)."""

import itertools
import os
import random
import subprocess
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from frugal_llm_forge import lifecycle as lc
from frugal_llm_forge import mcp_server as worker
from frugal_llm_forge.backends import llama_cpp

SEED = 13876


class FlagProperties(unittest.TestCase):
    def test_startup_no_constants(self):
        with patch.multiple(lc, os=SimpleNamespace(name="nt"), subprocess=SimpleNamespace()):
            self.assertEqual(lc.no_window_options(), {"creationflags": 0x08000000})

    def test_startup(self):
        rng = random.Random(SEED)
        for platform in ["nt", "posix"] * 12:
            with (
                self.subTest(platform=platform),
                patch.multiple(
                    lc,
                    os=SimpleNamespace(name=platform),
                    LOG_PATH=MagicMock(),
                    OWNER=MagicMock(),
                    file_lock=lambda *a: nullcontext(),
                    touch_activity=lambda: None,
                    MANAGED=True,
                    serve_command=lambda: ["fake-server"],
                    get_health=MagicMock(side_effect=[None, None, {"ok": 1}]),
                ),
                patch.object(subprocess, "Popen") as spawn,
            ):
                spawn.return_value.poll.return_value = None
                server = spawn.return_value.__enter__.return_value
                server.poll.return_value = server.wait.return_value = 0
                self.assertEqual(lc.ensure_running(5), {"ok": 1})
                self.assertEqual(lc.run_watchdog(str(rng.getrandbits(128))), 0)
                watchdog, child = spawn.call_args_list
                self.assertIn("--watchdog", watchdog.args[0])
                self.assertEqual(child.args[0], ["fake-server"])
                for call in (watchdog, child):
                    self.assertEqual(call.kwargs["stdin"], subprocess.DEVNULL)
                if platform == "nt":
                    self.assertEqual(watchdog.kwargs["creationflags"], 0x08000200)
                    self.assertEqual(child.kwargs["creationflags"], 0x08000000)
                else:
                    self.assertTrue(watchdog.kwargs["start_new_session"])
                    for call in (watchdog, child):
                        self.assertNotIn("creationflags", call.kwargs)

    def test_argv(self):
        rng = random.Random(SEED)
        with patch.dict(
            os.environ, {"FRUGAL_LLM_GGUF": "", "FRUGAL_LLM_MODEL": "", "LLAMA_SERVER_BIN": "fake.exe"}
        ):
            for case in range(100):
                pairs = [
                    ("--lazy-mode", "off"),
                    ("-fitt", "256"),
                    ("--load-mode", "none"),
                    ("--spec-type", "draft-mtp,ngram-mod"),
                    ("--spec-draft-p-min", "0.75"),
                    ("--cache-reuse", str(rng.choice([0, 128, 256]))),
                    ("--ctx-checkpoints", str(rng.randint(1, 32))),
                    ("--checkpoint-min-step", str(rng.choice([0, 1024, 8192]))),
                    ("--poll", str(rng.randint(0, 100))),
                    ("--poll-batch", str(case % 2)),
                    ("--cpu-mask", format(rng.randint(1, 65535), "x")),
                ]
                rng.shuffle(pairs)
                args = list(itertools.chain.from_iterable(pairs))
                profile = {
                    "modelInfo": {"path": "a b.gguf"},
                    "inference": {"model": "test"},
                    "lifecycle": {"args": args.copy()},
                }
                with self.subTest(case=case):
                    self.assertEqual(
                        llama_cpp.build_serve_command(profile, "localhost", 8080),
                        [
                            "fake.exe",
                            "-m",
                            "a b.gguf",
                            "--host",
                            "localhost",
                            "--port",
                            "8080",
                            "--alias",
                            "test",
                            *args,
                        ],
                    )

    def test_thinking(self):
        cases = list(
            itertools.product(
                ["llama_cpp", "fermion", "openai_compat"],
                [True, False],
                [True, False, None, 1, "true"],
                ["none", " OFF ", "false", "low", "high", "unknown"],
            )
        )
        random.Random(SEED).shuffle(cases)
        client = MagicMock()
        client.post.return_value.json.return_value = {"choices": [{"message": {"content": "ok"}}]}
        with patch.multiple(
            worker,
            _client_request=lambda callback, *a: callback(client),
            _cross_process_gpu_lock=nullcontext,
            _stock_httpx=lambda: False,
            FRUGAL_LLM_BASE_URL="http://localhost:8080/v1",
        ):
            for backend, managed, switch, effort in cases:
                with (
                    self.subTest(case=(backend, managed, switch, effort)),
                    patch.multiple(
                        lc,
                        BACKEND=SimpleNamespace(name=backend),
                        MANAGED=managed,
                        PORT=8080,
                        inference={"disableThinkingForNone": switch},
                        touch_activity=lambda: None,
                    ),
                ):
                    client.reset_mock()
                    self.assertTrue(worker._call_frugal_sync([], effort).startswith("ok"))
                    client.post.assert_called_once()
                    payload = client.post.call_args.kwargs["json"]
                    disabled = (
                        backend == "llama_cpp"
                        and managed
                        and switch is True
                        and effort in ("none", " OFF ", "false")
                    )
                    if disabled:
                        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})
                    else:
                        self.assertNotIn("chat_template_kwargs", payload)
                    self.assertEqual("reasoning_effort" in payload, backend == "fermion")


def test_same_name_function_and_binding_keep_source_lines():
    """A shared name need not pull every caller into a definition question."""
    from frugal_llm_forge import focus

    rng = random.Random(SEED)
    for i in range(50):
        name = f"read_value_{i}"
        fn = ["@decorate", f"async def {name}():", f"    return '결과 {i}'"]
        binding = [f"{name} = parser.read"]
        callers = "\n".join(f"def use_{j}(): return {name}()" for j in range(rng.randrange(8, 30)))
        sources = []
        expected = {}
        for path, body in (("first.py", fn), ("second.py", binding)):
            offset = rng.randrange(0, 90)
            sources.append((path, "\n" * offset + "\n".join(body) + "\n" + callers))
            expected[path] = [f"{n}: {line}" for n, line in enumerate(body, offset + 1)]
        rng.shuffle(sources)
        question = f"What does {name} return?"
        excerpt, names = focus.select(question, sources)
        assert name in names
        for path, lines in expected.items():
            section = excerpt.split(f"=== FILE: {path} === [EXCERPT]\n")[1].split("=== FILE:")[0]
            assert section.splitlines() == lines
        assert focus.select(f"Review all files for {name}", sources) is None
        assert focus.select(f"Who calls {name}()?", sources) is None
        assert focus.select("Explain unknown_symbol", sources) is None
