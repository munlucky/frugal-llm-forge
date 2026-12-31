"""Prompt pins, focused input and the prompt shapes that go with them."""

import asyncio
from itertools import count
from types import SimpleNamespace

import pytest

from neutrino2_kit import focus, lifecycle, pinned_serve
from neutrino2_kit import mcp_server as worker

SYSTEM, USER, MODEL, TOOL, END = 1, 2, 3, 4, 5


def make_runtime():
    """A runtime with Fermion's slot rules, which records how many tokens the engine reads."""

    class Runtime:
        model = "m"

        def __init__(self, folder=None):
            names = {"<|message_system|>": SYSTEM, "<|message_user|>": USER, "<|message_model|>": MODEL, "<|message_tool|>": TOOL,
                     "<|end_message|>": END}
            self.tok = SimpleNamespace(tok=SimpleNamespace(token_to_id=names.get))
            self.engine = SimpleNamespace(
                has_snapshots=lambda: True, has_disk_snapshots=lambda: True, snapshot_save_file=self._write)
            self.prefix_cache_enabled, self.prefix_cache_dir = folder is not None, folder
            self._conv_spill = {}
            self._gen_opener = [MODEL, 9]
            self._conv_max_tokens = 100000
            self._conv_snaps, self._conv_cur_slot, self._cached_ids = {}, None, []
            self.read, self.clock = 0, count()

        def _write(self, slot, path, token_ids):
            path.write_text("snapshot")
            return True

        def _spill_dir(self):
            (self.prefix_cache_dir / "spill").mkdir(exist_ok=True)
            return self.prefix_cache_dir / "spill"

        def _prefix_cache_key(self, ids):
            return f"{self.model}-{len(ids)}-{sum(ids)}", b""

        def _engine_prefill(self, tokens, need_logits):
            self.read += len(tokens)

        def _save_conv_snapshot(self):
            slot = self._conv_cur_slot
            if slot is None:
                free = [s for s in (2, 3) if s not in self._conv_snaps]
                slot = free[0] if free else min(self._conv_snaps, key=lambda s: self._conv_snaps[s]["used"])
            self._conv_snaps[slot] = {"ids": list(self._cached_ids), "used": next(self.clock)}
            self._conv_cur_slot = slot

        def _prefill_with_turn_snapshot(self, tokens, need_logits):
            self._engine_prefill(tokens, need_logits)
            self._cached_ids.extend(tokens)
            self._save_conv_snapshot()
            return "logits"

        def ask(self, prompt):
            """Restore the longest snapshot as Fermion does and return the tokens read."""
            before = self.read
            usable = [(len(r["ids"]), s) for s, r in self._conv_snaps.items()
                      if len(r["ids"]) < len(prompt) and prompt[:len(r["ids"])] == r["ids"]]
            size, self._conv_cur_slot = max(usable, default=(0, None))
            self._cached_ids = prompt[:size]
            if size:
                self._conv_snaps[self._conv_cur_slot]["used"] = next(self.clock)
            assert self._prefill_with_turn_snapshot(prompt[size:], True) == "logits"
            assert self._cached_ids == prompt
            return self.read - before

    class State:
        def status_payload(self):
            return {"status": "ok"}

    return Runtime, State


def prompt(question, size=5000):
    return [SYSTEM, *[7] * size, END, USER, *question, END]


def test_pin_reads_material_once():
    stock, _ = make_runtime()
    runtime = stock()
    assert [runtime.ask(prompt([q])) for q in (10, 11)] == [5005, 5005]

    pinned, state = make_runtime()
    pinned_serve.install(pinned, state)
    runtime = pinned()
    # The first request reads nothing twice. Every later question reads only itself.
    assert [runtime.ask(prompt([q])) for q in (10, 11, 12, 13)] == [5005, 3, 3, 3]
    assert runtime.ask(prompt([13])) == 3
    # A short conversation continues from the pin. A long one gets its own slot beside it.
    assert runtime.ask([*prompt([13]), MODEL, 8, END, USER, 14, END]) == 9
    long = [*prompt([13]), MODEL, *[8] * 2000, END, USER, 14, END]
    assert runtime.ask(long) == 2008
    assert runtime.ask([*long, MODEL, 8, END, USER, 15, END]) == 6
    assert runtime.ask(prompt([16])) == 3
    assert state().status_payload() == {"status": "ok", "prompt_pins": True}


def test_pins_survive_a_restart(tmp_path):
    runtime_class, state = make_runtime()
    pinned_serve.install(runtime_class, state, "1")
    runtime_class(tmp_path).ask(prompt([10]))
    record, = runtime_class(tmp_path)._conv_spill.values()
    assert record["ids"] == prompt([10])[:5002]
    # Fermion deletes the file that it loads. The stored pin stays for the next restart.
    record["path"].unlink()
    assert len(runtime_class(tmp_path)._conv_spill) == 1
    for size in range(5001, 5008):
        runtime_class(tmp_path).ask(prompt([10], size))
    assert len(runtime_class(tmp_path)._conv_spill) == pinned_serve.MAX_DISK_PINS
    # Another model or a damaged token list must not match.
    next((tmp_path / "kit_pins_1").glob("*.ids")).write_bytes(b"123")
    runtime_class(tmp_path)
    runtime_class.model = "other"
    assert not runtime_class(tmp_path)._conv_spill


@pytest.mark.parametrize("ids, cut", [
    ([SYSTEM, *[7] * 40, END, USER, 8, END], 42),
    ([SYSTEM, 7, END, USER, 8, END, USER, 9, END], 6),
    ([SYSTEM, *[7] * 40, END, SYSTEM, 6, END, USER, 8, END], 42),
    ([SYSTEM, 7, END], 0),
    # Role markers inside a file or a question are text.
    ([SYSTEM, *[7] * 40, MODEL, 7, USER, 7, END, USER, 8, USER, 9, END], 46),
    ([SYSTEM, 7, END, USER, 8, END, MODEL, 9, END, USER, 8, END], 0),
])
def test_boundary(ids, cut):
    assert pinned_serve.boundary(ids, SYSTEM, USER, {MODEL, TOOL}, {END}) == cut


def test_pin_with_thinking_off():
    runtime_class, state = make_runtime()
    pinned_serve.install(runtime_class, state)
    runtime = runtime_class()
    opener = runtime._gen_opener
    assert [runtime.ask(prompt([q]) + opener) for q in (10, 11)] == [5007, 5]


@pytest.mark.parametrize("size, second", [(509, 514), (510, 3), (700, 3)])
def test_small_pin_is_memory_only(tmp_path, size, second):
    runtime_class, state = make_runtime()
    pinned_serve.install(runtime_class, state)
    runtime = runtime_class(tmp_path)
    assert runtime.ask(prompt([10], size=size)) == size + 5
    assert runtime.ask(prompt([11], size=size)) == second
    assert not list(tmp_path.rglob("*.fkvsnap"))
    # Changed source cannot reuse the previous snapshot.
    changed = prompt([12], size=size)
    changed[1] = 42
    assert runtime.ask(changed) == len(changed)


def test_short_prompts_are_not_pinned():
    runtime_class, state = make_runtime()
    pinned_serve.install(runtime_class, state)
    runtime = runtime_class()
    runtime.ask(prompt([10], size=100))
    assert not runtime.__dict__.get("_pins")


def test_entry(monkeypatch, tmp_path):
    python = tmp_path / "python3"
    python.write_text("")
    python.chmod(0o755)
    script = tmp_path / "fermion"
    monkeypatch.setattr(lifecycle, "FERMION_BIN", str(script))
    assert lifecycle.fermion_entry() == [str(script)]
    script.write_text(f"#!{python}\n")
    entry = lifecycle.fermion_entry()
    assert entry[0] == str(python) and entry[1].endswith("pinned_serve.py")
    script.write_text("#!/usr/bin/env python3\n")
    assert lifecycle.fermion_entry() == [str(script)]


SOURCE_A = '''LIMIT = 3


def helper(x):
    return x + LIMIT


def target_fn(x):
    return helper(x)


class Box:
    def open(self):
        return self.close()

    def close(self):
        return None
'''
SOURCE_B = "from a import target_fn\n\n\ndef outside():\n    return target_fn(1)\n"
FILES = [("/w/a.py", SOURCE_A), ("/w/b.py", SOURCE_B)]


@pytest.mark.parametrize("task, names", [
    ("What does `target_fn` return?", ["target_fn", "helper"]),
    ("What does target_fn return in a.py?", ["target_fn", "helper"]),
    ("Explain a.py:14", ["Box.open", "Box.close"]),
    ('File "/w/b.py", line 5, in outside', ["outside", "target_fn"]),
    ("Who calls target_fn()?", ["target_fn", "outside", "helper"]),
    ("Review everything for bugs in `target_fn`", None),
    ("이 코드 전체를 설명해줘", None),
    ("How does it work?", None),
    ("Does `target_fn` run when all lists are empty?", ["target_fn", "helper"]),
    ("Does `target_fn` run in all files?", None),
])
def test_select(task, names):
    result = focus.select(task, FILES)
    assert (result and result[1]) == names


def test_select_output():
    excerpts, _ = focus.select("What does `target_fn` return?", FILES)
    assert "=== FILE: /w/a.py ===" in excerpts and "/w/b.py" not in excerpts
    assert "9:     return helper(x)" in excerpts and "class Box" not in excerpts
    assert focus.select("`f`", [("/w/x.js", "function f() {}")]) is None


@pytest.fixture
def capture(monkeypatch):
    class Sent(list):
        effort = None

    sent = Sent()

    def call(messages, effort, max_tokens):
        sent.append(messages)
        sent.effort = effort
        return "answer"

    monkeypatch.setattr(worker, "_call_neutrino2_sync", call)
    monkeypatch.setattr(worker, "_hot_bundles", worker.deque(maxlen=4))
    monkeypatch.setattr(worker, "_server_pins", True)
    monkeypatch.setattr(worker, "_FOCUS_MIN_CHARS", 1000)
    return sent


def test_auto_detail(tmp_path, capture):
    path = tmp_path / "a.py"
    path.write_text(SOURCE_A + "\n\ndef other():\n" + "    print('unrelated')\n" * 200)

    def analyze(task, **kw):
        reply = asyncio.run(worker.neutrino2_analyze_files([str(path)], task, **kw))
        return reply, "\n".join(m["content"] for m in capture[-1])

    reply, text = analyze("What does `target_fn` return?")
    assert "unrelated" not in text and "9:     return helper(x)" in text
    assert "target_fn, helper" in reply and "Focused input" in reply
    reply, text = analyze("What does `target_fn` return?", detail="full")
    assert "unrelated" in text and "Coverage" not in reply
    # The server still holds the complete files now, so they cost less than a new excerpt.
    assert "unrelated" in analyze("What does `target_fn` return?")[1]
    # Patches share the files with the analysis.
    asyncio.run(worker.neutrino2_draft_patch([str(path)], "Rename it"))
    assert capture[-1][:2] == capture[-2][:2]


@pytest.mark.parametrize("task, kwargs, effort", [
    ("What does `target_fn` return?", {}, "none"),
    ("What does `target_fn` return?", {"detail": "full"}, "none"),
    ("What does `target_fn` return?", {"reasoning_effort": "low"}, "low"),
    ("What does `target_fn` return? Why?", {}, "none"),
    ("Explain `target_fn` in detail.", {}, "none"),
    ("Is there a bug in `target_fn`?", {}, "none"),
    ("What does `target_fn(12)` return?", {}, "none"),
    ("How does this work?", {}, "none"),
    ("Explain this.", {"reasoning_effort": "auto"}, "none"),
    ("Explain this.", {"reasoning_effort": "medium"}, "medium"),
    ("What does this expose?", {"detail": "skeleton"}, "none"),
    ("한국어로 정리해 줘.\n근거도 포함해 줘.", {}, "none"),
])
def test_fixed_analysis_effort(tmp_path, capture, task, kwargs, effort):
    path = tmp_path / "a.py"
    path.write_text(SOURCE_A)
    asyncio.run(worker.neutrino2_analyze_files([str(path)], task, **kwargs))
    assert capture.effort == effort
    request = capture[-1][-1]["content"]
    assert task in request and "file:line" in request and "missing definitions" in request
    if kwargs.get("detail") == "skeleton":
        assert "Do not infer implementation details" in request
    assert worker._normalize_reasoning_effort("auto") == "low"


def test_full_analysis_skips_symbol_selection(tmp_path, monkeypatch, capture):
    path = tmp_path / "a.py"
    path.write_text(SOURCE_A)
    monkeypatch.setattr(focus, "select", lambda *_: pytest.fail("unnecessary selection"))
    asyncio.run(worker.neutrino2_analyze_files([str(path)], "What does `target_fn` return?", detail="full"))
    assert "9:     return helper(x)" in capture[-1][1]["content"]


def test_shape_without_pins():
    messages = worker._bundle_messages("S", "Files", "x\nHost: y\n" * 400, "task")
    folded = worker._without_pins(messages)
    assert [m["role"] for m in folded] == ["system", "user"] and folded[1]["content"] == "task"
    assert "\n Host:" in folded[0]["content"] and "\nHost:" not in folded[0]["content"]
    small = worker._without_pins(worker._bundle_messages("S", "Files", "x", "task"))
    assert small[0]["content"] == "S" and small[1]["content"].endswith("Files:\nx\n\ntask")
    chat = [{"role": "system", "content": "S"}, {"role": "user", "content": "Q"}]
    assert worker._without_pins(chat) is chat
