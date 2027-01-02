"""Process-local and persistent LRU for deterministic file analyses."""

import codecs
import hashlib
import io
import json
import os
import sqlite3
import stat
import threading
import time
from collections import OrderedDict
from contextlib import closing
from pathlib import Path

from .locking import file_lock

VERSION = 1
MEMORY_LIMIT = (64, 4 * 1024 * 1024)
DISK_LIMIT = (512, 32 * 1024 * 1024)
_FOOTER = "\n\n---\n[frugal-llm-worker | "
_memory = OrderedDict()
_memory_bytes = 0
_lock = threading.Lock()


class IncompleteReply(str):
    """Preserve the ordinary tool response while excluding incomplete generations."""


def read_snapshot(path, cap):
    """Hash raw bytes and decode just the bounded prompt prefix from that same stream."""
    decoder = io.IncrementalNewlineDecoder(codecs.getincrementaldecoder("utf-8")("replace"), True)
    digest = hashlib.sha256()
    chunks = []
    remaining = cap + 1
    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise OSError("Expected a regular file")
        # Never chase a growing log beyond its size at open.
        unread = info.st_size
        while True:
            data = stream.read(min(65536, unread))
            unread -= len(data)
            digest.update(data)
            if remaining:
                chunk = decoder.decode(data, final=not data)[:remaining]
                chunks.append(chunk)
                remaining -= len(chunk)
            if not data:
                break
    return "".join(chunks)[:cap], not remaining, digest.hexdigest()


def cache_key(**inputs):
    encoded = json.dumps([VERSION, inputs], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def cacheable(reply):
    content = reply.rpartition(_FOOTER)[0] if _FOOTER in reply else reply
    return (not isinstance(reply, IncompleteReply) and bool(content.strip())
            and not content.lstrip().upper().startswith("ERROR"))


def historical(reply):
    content, marker, stats = reply.rpartition(_FOOTER)
    if marker:
        return content + marker + "response_cache=hit | historical inference stats | " + stats
    return reply + _FOOTER + "response_cache=hit]"


def _remember(index, data):
    global _memory_bytes
    count, size = MEMORY_LIMIT
    _memory_bytes -= len(_memory.pop(index, b""))
    if len(data) <= size:
        _memory[index] = data
        _memory_bytes += len(data)
    while len(_memory) > count or _memory_bytes > size:
        _memory_bytes -= len(_memory.popitem(last=False)[1])


def directory(state):
    return Path(os.getenv("FRUGAL_LLM_CACHE_DIR") or state / "responses").absolute()


def _valid(key, data, checksum):
    return (isinstance(key, str) and isinstance(data, bytes)
            and hashlib.sha256(key.encode() + data).digest() == checksum)


def restore(directory):
    """Fill the process LRU from recent disk records before accepting stdio requests."""
    path = directory / "responses.sqlite3"
    if not path.is_file():
        return
    count, remaining = MEMORY_LIMIT
    recent = []
    try:
        with _lock, file_lock(directory / "responses.lock", 0.5), closing(sqlite3.connect(path, timeout=0.25)) as db:
            rows = db.execute(
                "SELECT key, data, checksum FROM replies ORDER BY used DESC, rowid DESC LIMIT ?", (count,)
            )
            for key, data, checksum in rows:
                if not _valid(key, data, checksum):
                    continue
                if len(data) > remaining:
                    break
                recent.append((key, data))
                remaining -= len(data)
            for key, data in reversed(recent):
                _remember((directory, key), data)
    except (OSError, sqlite3.Error):
        # Normal lookup handles recovery under the writer lock.
        return


def _transaction(path, key, data):
    with closing(sqlite3.connect(path, timeout=0.25)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS replies (
            key TEXT PRIMARY KEY, data BLOB NOT NULL, checksum BLOB NOT NULL, used INTEGER NOT NULL
        )""")
        now = time.time_ns()
        if data is None:
            row = db.execute("SELECT data, checksum FROM replies WHERE key=?", (key,)).fetchone()
            if row is None:
                return None
            data, checksum = row
            if not _valid(key, data, checksum):
                db.execute("DELETE FROM replies WHERE key=?", (key,))
                return None
            db.execute("UPDATE replies SET used=? WHERE key=?", (now, key))
            return data

        checksum = hashlib.sha256(key.encode() + data).digest()
        db.execute("INSERT OR REPLACE INTO replies VALUES (?,?,?,?)", (key, data, checksum, now))
        count, size = DISK_LIMIT
        db.execute("""DELETE FROM replies WHERE key IN (
            SELECT key FROM (
                SELECT key, row_number() OVER w AS n, sum(length(data)) OVER w AS bytes
                FROM replies WINDOW w AS (ORDER BY used DESC, rowid DESC)
            ) WHERE n > ? OR bytes > ?
        )""", (count, size))


def _disk(directory, key, data=None):
    path = directory / "responses.sqlite3"
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        # All clients close SQLite before releasing this lock, including during recovery.
        with file_lock(directory / "responses.lock", 0.5):
            try:
                return _transaction(path, key, data)
            except sqlite3.DatabaseError as exc:
                if getattr(exc, "sqlite_errorcode", None) not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
                    raise
                for suffix in ("-wal", "-shm", "-journal"):
                    path.with_name(path.name + suffix).unlink(missing_ok=True)
                from tempfile import NamedTemporaryFile

                with NamedTemporaryFile(dir=directory, delete=False) as fresh:
                    pass
                try:
                    _transaction(fresh.name, key, data)
                    os.replace(fresh.name, path)
                finally:
                    Path(fresh.name).unlink(missing_ok=True)
    except (OSError, sqlite3.Error):
        # A locked, full or read-only cache must never suppress real inference on a miss.
        return None


def lookup(directory, key):
    with _lock:
        index = directory, key
        if index in _memory:
            _memory.move_to_end(index)
            return historical(_memory[index].decode())
        data = _disk(directory, key)
        if data is not None:
            _remember(index, data)
            return historical(data.decode())


def store(directory, key, reply, coverage=""):
    if not cacheable(reply):
        return
    data = (reply + coverage).encode()
    with _lock:
        _remember((directory, key), data)
        if len(data) <= DISK_LIMIT[1]:
            _disk(directory, key, data)
