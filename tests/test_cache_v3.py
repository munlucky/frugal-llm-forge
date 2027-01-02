"""Offline tests for file-analysis reuse. No live inference, state, or transport."""

import asyncio
import hashlib
import io
import os
import random
import sqlite3
from contextlib import closing, nullcontext
from types import SimpleNamespace

import pytest

from frugal_llm_forge import mcp_server as worker
from frugal_llm_forge import response_cache as cache


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("FRUGAL_LLM_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("FRUGAL_LLM_DISABLE_CACHE", raising=False)
    monkeypatch.setattr(cache, "_memory", cache.OrderedDict())
    monkeypatch.setattr(cache, "_memory_bytes", 0)
    monkeypatch.setattr(worker, "_cross_process_gpu_lock", nullcontext)
    monkeypatch.setattr(worker._lifecycle, "touch_activity", lambda: None)
    monkeypatch.setattr(worker, "_client_request", lambda *args: pytest.fail("unexpected backend"))


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def infer(messages, effort, max_tokens):
        seen.append(messages)
        return "answer\n\n---\n[frugal-llm-worker | local_in=100 | infer=9.1s]"

    monkeypatch.setattr(worker, "_call_frugal_sync", infer)
    return seen


def analyze(*paths, task="explain", **kwargs):
    return asyncio.run(worker.frugal_analyze_files([str(p) for p in paths], task, **kwargs))


def hit(reply):
    return "response_cache=hit" in reply


def test_snapshot_matches_text_reader(tmp_path):
    rng = random.Random(15)
    path = tmp_path / "input"
    for n in [0, 1, 17, 65534, 65535, 65536, 131072]:
        for suffix in [b"\r\n", "한글".encode(), rng.randbytes(19)]:
            data = b"a" * n + suffix + b"\r"
            path.write_bytes(data)
            expected = io.TextIOWrapper(io.BytesIO(data), encoding="utf-8", errors="replace").read()
            for cap in (1, n, n + 1, n + 5, len(expected)):
                assert cache.read_snapshot(path, cap) == (
                    expected[:cap], len(expected) > cap, hashlib.sha256(data).hexdigest(),
                )


def test_reordered_paths_tail_edits_and_coverage(tmp_path, calls):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_bytes(b"abcdef" + b"x" * 100000)
    b.write_bytes(b"\xff")
    original = analyze(a, b, max_chars_per_file=3)
    result = analyze(b, a, max_chars_per_file=3)
    assert not hit(original) and hit(result)
    assert "historical" in result and "infer=9.1s" in result
    assert result.split("[Coverage Notice]")[1] == original.split("[Coverage Notice]")[1]
    assert "1: abc" in calls[0][1]["content"] and "abcdef" not in calls[0][1]["content"]
    for path, byte in [(a, b"y"), (b, b"\xfe")]:
        ts = path.stat().st_mtime_ns
        with path.open("r+b") as f:
            f.seek(-1, 2)
            f.write(byte)
        os.utime(path, ns=(ts, ts))
        assert not hit(analyze(a, b, max_chars_per_file=3))
    assert len(calls) == 3


def test_parameters_paths_and_runtime_identity(tmp_path, calls, monkeypatch):
    a, b = tmp_path / "a", tmp_path / "b"
    for p in [a, b]:
        p.write_text("x=1")
    for kwargs in [{}, {"task": "another"}, {"detail": "skeleton"}, {"detail": "full"},
                   {"reasoning_effort": "low"}, {"max_tokens": 96}, {"max_chars_per_file": 999}]:
        assert not hit(analyze(a, **kwargs))
        assert hit(analyze(a, **kwargs))
    assert not hit(analyze(b))
    for obj, name, value in [
        (worker, "FRUGAL_LLM_MODEL", "other-model"),
        (worker, "FRUGAL_LLM_BASE_URL", "http://example.invalid"),
        (worker, "LOW_THINKING_TOKENS", 777),
        (worker._lifecycle, "PROFILE", {"id": "different"}),
        (worker._lifecycle, "BACKEND", SimpleNamespace(name="another")),
        (cache, "VERSION", 890),
    ]:
        monkeypatch.setattr(obj, name, value)
        assert not hit(analyze(a))
    assert len(calls) == 14


def test_sampling_bypasses_cache(monkeypatch, tmp_path):
    path = tmp_path / "file"
    path.write_text("1")
    seen = []

    def infer(messages, effort, max_tokens, temperature=0):
        seen.append(temperature)
        return "ok"

    monkeypatch.setattr(worker, "_call_frugal_sync", infer)
    for temperature in [0, 0, 0.1, 0.1]:
        asyncio.run(worker._analyze_files([str(path)], "read", "", "none", 100, 100, "full", temperature))
    assert seen == [0, 0.1, 0.1]


def test_denial_skips_and_disable(tmp_path, calls, monkeypatch):
    a = tmp_path / "a"
    a.write_text("safe")
    monkeypatch.setenv("FRUGAL_LLM_DISABLE_CACHE", "1")
    for _ in range(2):
        assert not hit(analyze(a))
    assert not (tmp_path / "cache").exists()
    monkeypatch.delenv("FRUGAL_LLM_DISABLE_CACHE")
    assert not hit(analyze(a))
    assert hit(analyze(a))
    assert "DENIED" in analyze(a, workspace_root=str(tmp_path / "other"))
    assert "DENIED" in analyze(tmp_path / ".env.fake")
    reply = analyze(a, tmp_path / "missing")
    assert not hit(reply) and "Skipped" in reply
    assert len(calls) == 4


@pytest.mark.parametrize("text,finish", [(" ", "stop"), ("ERROR: busy", "stop"), ("partial", "length")])
def test_incomplete_results(tmp_path, monkeypatch, text, finish):
    a = tmp_path / "a"
    a.write_text("source")
    requests = []

    def request(*args):
        requests.append(1)
        choice = {"message": {"content": text}, "finish_reason": finish}
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"choices": [choice]})

    monkeypatch.setattr(worker, "_client_request", request)
    for _ in range(2):
        assert not hit(analyze(a))
    assert len(requests) == 2


def test_exception_and_edit_during_inference(tmp_path, monkeypatch):
    a = tmp_path / "a"
    a.write_text("before")
    seen = []

    def infer(messages, *args):
        seen.append(messages)
        if len(seen) == 1:
            raise ValueError("offline")
        a.write_text("after")
        return "ok"

    monkeypatch.setattr(worker, "_call_frugal_sync", infer)
    with pytest.raises(ValueError, match="offline"):
        analyze(a)
    assert not hit(analyze(a))
    assert not hit(analyze(a))
    assert hit(analyze(a))
    assert "before" in seen[1][1]["content"] and "after" in seen[2][1]["content"]


def test_disk_restart_wal_corruption_and_fallback(tmp_path, calls, monkeypatch):
    monkeypatch.setattr(cache, "MEMORY_LIMIT", (0, 0))
    a = tmp_path / "a"
    a.write_text("source")
    assert not hit(analyze(a)) and hit(analyze(a))
    db = tmp_path / "cache" / "responses.sqlite3"
    with closing(sqlite3.connect(db)) as conn, conn:
        assert conn.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        conn.execute("UPDATE replies SET data=?", (b"damaged",))
    assert not hit(analyze(a)) and hit(analyze(a))
    db.write_bytes(b"not a database" * 100)
    assert not hit(analyze(a)) and hit(analyze(a))
    monkeypatch.setenv("FRUGAL_LLM_CACHE_DIR", str(a))
    assert not hit(analyze(a))
    assert len(calls) == 4


@pytest.mark.parametrize("limits", [(2, 100), (20, 6)])
@pytest.mark.parametrize("tier", ["memory", "disk"])
def test_lru_bytes_and_count(tmp_path, monkeypatch, limits, tier):
    monkeypatch.setattr(cache, "MEMORY_LIMIT", limits if tier == "memory" else (0, 0))
    monkeypatch.setattr(cache, "DISK_LIMIT", limits if tier == "disk" else (0, 0))
    for key in "ab":
        cache.store(tmp_path, key, "한")
    assert hit(cache.lookup(tmp_path, "a"))
    cache.store(tmp_path, "c", "글")
    assert cache.lookup(tmp_path, "b") is None
    assert hit(cache.lookup(tmp_path, "a")) and hit(cache.lookup(tmp_path, "c"))


def test_restore_checks_bytes_capacity_and_corruption(tmp_path, monkeypatch, calls):
    a = tmp_path / "input.py"
    a.write_bytes(b"x=1")
    assert not hit(analyze(a))
    directory = tmp_path / "cache"
    cache._memory.clear()
    monkeypatch.setattr(cache, "_memory_bytes", 0)
    cache.restore(directory)
    assert len(cache._memory) == 1
    assert hit(analyze(a))
    a.write_bytes(b"x=2")
    assert not hit(analyze(a))
    assert len(calls) == 2
    with closing(sqlite3.connect(directory / "responses.sqlite3")) as db, db:
        db.execute("UPDATE replies SET data=?", (b"wrong",))
    cache._memory.clear()
    monkeypatch.setattr(cache, "_memory_bytes", 0)
    cache.restore(directory)
    assert not cache._memory
    for key in "abc":
        cache.store(directory, key, "한")
    cache._memory.clear()
    monkeypatch.setattr(cache, "_memory_bytes", 0)
    monkeypatch.setattr(cache, "MEMORY_LIMIT", (3, 6))
    cache.restore(directory)
    assert list(cache._memory) == [(directory, "b"), (directory, "c")]
