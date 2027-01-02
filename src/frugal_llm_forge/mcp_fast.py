"""Serve the common MCP session without loading the SDK.

The SDK, pydantic and httpx cost far more to import than a session costs to answer. The
replies to initialize and the list methods never change for one SDK version and one set of tool
signatures, so mcp_catalog holds the SDK's own output for them. Only messages whose SDK
answer is certain are handled here. At the first other message the real SDK server takes
over the connection for good, after a replay of the handshake, so every error, validation
detail and rare method stays the SDK's own.

After an SDK upgrade or a change to a tool signature, run
`python -m frugal_llm_forge.mcp_fast` to refresh the catalog. Until then a mismatch only
disables this shortcut.
"""

import json
import os
import re
import sys
import threading
from _queue import SimpleQueue


class _Cancelled(BaseException):
    pass


def _refuse(value):
    raise ValueError(value)


_decode = json.JSONDecoder(parse_constant=_refuse).decode
_MAX_ID = 2**53
# Clients may ask for all of these right after the handshake.
_LISTS = ("tools/list", "prompts/list", "resources/list", "resources/templates/list")


def signature(worker):
    """Everything about the tools that the SDK turns into schemas."""
    return repr([worker.SERVER_NAME] + [
        (fn.__name__, fn.__doc__, fn.__annotations__, fn.__defaults__,
         fn.__code__.co_varnames[:fn.__code__.co_argcount])
        for fn in worker._TOOLS
    ])


def _compatible_catalog(worker, catalog):
    current = signature(worker)
    if current == catalog.SIGNATURE:
        return catalog
    if os.name != "nt" or sys.version_info < (3, 13):
        return None

    # Python 3.13 removes the suite indentation from multiline docstrings.
    # Reconcile only that change and emit this interpreter's exact descriptions.
    from types import SimpleNamespace

    listing = json.loads(catalog.LISTS["tools/list"])
    expected = catalog.SIGNATURE
    for fn, tool in zip(worker._TOOLS, listing["tools"]):
        old = tool["description"]
        if fn.__doc__ != old.replace("\n    ", "\n"):
            return None
        expected = expected.replace(repr(old), repr(fn.__doc__), 1)
        tool["description"] = fn.__doc__
    if current != expected:
        return None
    lists = catalog.LISTS.copy()
    lists["tools/list"] = json.dumps(listing, ensure_ascii=False, separators=(",", ":"))
    return SimpleNamespace(INITIALIZE=catalog.INITIALIZE, LISTS=lists)


def _installed(versions):
    """Compare installed SDK versions by directory name. importlib.metadata is slow."""
    for package, version in versions.items():
        for folder in sys.path:
            if os.path.isfile(os.path.join(folder, package, "__init__.py")):
                if not os.path.isdir(os.path.join(folder, f"{package}-{version}.dist-info")):
                    return False
                break
        else:
            return False
    return True


def _is(kind):
    return lambda v: type(v) is kind


def _checker(annotation):
    """Exact JSON types only. The SDK also coerces, so leave everything else to it."""
    simple = {"str": _is(str), "bool": _is(bool), "int": lambda v: type(v) is int and abs(v) < _MAX_ID}
    if annotation in simple:
        return simple[annotation]
    if annotation == "list[str]":
        return lambda v: type(v) is list and all(type(x) is str for x in v)
    if annotation == "list[str] | None":
        return lambda v: v is None or type(v) is list and all(type(x) is str for x in v)
    if annotation.startswith("Literal["):
        choices = [x.strip()[1:-1] for x in annotation[8:-1].split(",")]
        return lambda v: type(v) is str and v in choices
    return lambda v: False


def _tool_table(tools):
    table = {}
    for fn in tools:
        names = fn.__code__.co_varnames[:fn.__code__.co_argcount]
        required = names[:len(names) - len(fn.__defaults__ or ())]
        table[fn.__name__] = fn, {n: _checker(fn.__annotations__[n]) for n in names}, set(required)
    return table


def _strings(value, allowed, required=()):
    return (
        type(value) is dict and value.keys() <= set(allowed) and value.keys() >= set(required)
        and all(type(v) is str for v in value.values())
    )


def _plain_initialize(params):
    if type(params) is not dict or params.keys() != {"protocolVersion", "capabilities", "clientInfo"}:
        return False
    info, capabilities = params["clientInfo"], params["capabilities"]
    if type(capabilities) is not dict or type(info) is not dict:
        return False
    icons = info.get("icons", [])
    info = {k: v for k, v in info.items() if k != "icons"}
    if not _strings(info, ("name", "version", "title", "description", "websiteUrl"), ("name", "version")):
        return False
    if type(icons) is not list or not all(_strings(i, ("src", "mimeType"), ("src",)) for i in icons):
        return False
    for name, value in capabilities.items():
        if type(value) is not dict:
            return False
        if name == "roots":
            valid = not value or value.keys() == {"listChanged"} and type(value["listChanged"]) is bool
        elif name == "elicitation":
            valid = value.keys() <= {"form", "url"} and not any(v != {} for v in value.values())
        elif name in ("experimental", "extensions"):
            valid = all(type(v) is dict for v in value.values())
        else:
            valid = name == "sampling" and not value
        if not valid:
            return False
    return True


def _plain_params(params, keys=()):
    """Accept absent params, or the given keys plus an ordinary _meta."""
    if params is None:
        return not keys
    if type(params) is not dict or params.keys() - {"_meta"} != set(keys):
        return False
    meta = params.get("_meta", {})
    return (
        type(meta) is dict and type(meta.get("progressToken", 0)) in (int, str)
        and not any("modelcontextprotocol" in k for k in meta)
    )


def _request_id(value):
    """Return the key under which the SDK correlates an id, or None if it needs the SDK."""
    if type(value) is int and abs(value) < _MAX_ID:
        return value
    if type(value) is str:
        return int(value) if re.fullmatch(r"-?(0|[1-9][0-9]{0,14})", value) else value
    return None


def _encode(message):
    return json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def _divert(fd, target):
    """Move a wire descriptor out of reach of tools and child processes, as the SDK does."""
    if os.name == "nt":
        import msvcrt

        private = os.dup(fd)
        msvcrt.setmode(private, os.O_BINARY)
    else:
        import fcntl

        private = fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 3)
    os.dup2(target, fd)
    return private


class _Session:
    def __init__(self, worker, catalog, wire_in, wire_out):
        self.worker = worker
        self.catalog = catalog
        self.tools = _tool_table(worker._TOOLS)
        self.wire_in, self.wire_out = wire_in, wire_out
        self.write_lock = threading.Lock()
        # Tool code between blocking calls runs one at a time, as on an event loop.
        self.turn = threading.Lock()
        self.state_lock = threading.Lock()
        self.running = {}
        self.jobs, self.workers, self.idle = SimpleQueue(), 0, 0
        self.handshake = []
        self.version = None

    def write(self, data):
        with self.write_lock:
            view = memoryview(data)
            while view:
                view = view[os.write(self.wire_out, view):]

    # Tool calls

    def _submit(self, *job):
        with self.state_lock:
            # Reuse idle threads. Each one keeps its backend connection open.
            if self.idle:
                self.idle -= 1
            else:
                self.workers += 1
                threading.Thread(target=self._work).start()
        self.turn.acquire()  # Released by the worker. Keeps calls in arrival order.
        self.jobs.put(job)

    def _work(self):
        while (job := self.jobs.get()) is not None:
            try:
                self._run(*job)
            except OSError:
                pass  # The client closed its end.
            with self.state_lock:
                self.idle += 1

    def _run(self, key, token, request_id, fn, arguments):
        def blocking(call, *args):
            self.turn.release()
            try:
                return call(*args)
            finally:
                self.turn.acquire()
                if self.running.get(key) is not token:
                    raise _Cancelled

        self.worker._job.call = blocking
        try:
            coroutine = fn(**arguments)
            try:
                coroutine.send(None)
                raise RuntimeError("tool awaited something other than _in_thread")
            except StopIteration as done:
                text, failed = done.value, False
            finally:
                coroutine.close()
            text.encode()
        except _Cancelled:
            return
        except Exception:
            import logging

            logger = logging.getLogger(__name__)
            logger.exception("Tool %r raised an unexpected exception", fn.__name__)
            text, failed = f"Error executing tool {fn.__name__}", True
        finally:
            self.turn.release()
        result = {"content": [{"text": text, "type": "text"}], "isError": failed}
        if not failed:
            result["structuredContent"] = {"result": text}
        with self.state_lock:
            if self.running.get(key) is not token:
                return
            del self.running[key]
        self.write(_encode({"jsonrpc": "2.0", "id": request_id, "result": result}))

    def _cancel(self, message):
        params = message.get("params")
        key = _request_id(params.get("requestId")) if type(params) is dict else None
        with self.state_lock:
            self.running.pop(key, None)

    def finish(self):
        """Answer interrupted calls as the SDK does at end of input."""
        with self.state_lock:
            interrupted, self.running = self.running, {}
        for token in interrupted.values():
            error = {"code": -32000, "message": "Connection closed"}
            try:
                self.write(_encode({"jsonrpc": "2.0", "id": token[0], "error": error}))
            except OSError:
                break
        for _ in range(self.workers):
            self.jobs.put(None)

    # Messages

    def handle(self, line):
        """Answer one line, or return False without side effects."""
        try:
            text = line.decode()
            if "\r" in text[:-2]:
                return False
            message = _decode(text)
            if "\\ud" in text or "\\uD" in text:
                _encode(message)  # Fails on a lone surrogate.
        except (ValueError, RecursionError):
            return False
        if type(message) is not dict or message.get("jsonrpc") != "2.0":
            return False
        if not message.keys() <= {"jsonrpc", "id", "method", "params"}:
            return False
        method, params = message.get("method"), message.get("params")
        if "params" in message and type(params) is not dict:
            return False
        if "id" not in message:
            return self._notification(line, message, method, params)
        request_id = message["id"]
        key = _request_id(request_id)
        if key is None:
            return False
        if self.version is None:
            if method != "initialize" or not _plain_initialize(params):
                return False
            if type(params["protocolVersion"]) is not str:
                return False
            reply = self.catalog.INITIALIZE.get(params["protocolVersion"])
            if reply is None:
                return False
            self.version = params["protocolVersion"]
            self.handshake.append(line)
            return self._reply(request_id, reply)
        if len(self.handshake) < 2:
            return False
        if method == "ping" and _plain_params(params):
            return self._reply(request_id, "{}")
        if type(method) is str and method in self.catalog.LISTS and _plain_params(params):
            return self._reply(request_id, self.catalog.LISTS[method])
        if method == "tools/call" and params is not None and _plain_params(params, ("name", "arguments")):
            return self._call(key, request_id, params["name"], params["arguments"])
        return False

    def _reply(self, request_id, result):
        head = json.dumps(request_id, ensure_ascii=False)
        self.write(f'{{"jsonrpc":"2.0","id":{head},"result":{result}}}\n'.encode())
        return True

    def _notification(self, line, message, method, params):
        if len(self.handshake) == 1 and method == "notifications/initialized" and _plain_params(params):
            self.handshake.append(line)
            return True
        if len(self.handshake) == 2 and method == "notifications/cancelled" and params is not None:
            self._cancel(message)
            return True
        return False

    def _call(self, key, request_id, name, arguments):
        if type(name) is not str or name not in self.tools or type(arguments) is not dict:
            return False
        fn, checks, required = self.tools[name]
        if not required <= arguments.keys() <= checks.keys():
            return False
        if not all(checks[k](v) for k, v in arguments.items()):
            return False
        token = [request_id]
        with self.state_lock:
            if key in self.running:
                return False
            self.running[key] = token
        self._submit(key, token, request_id, fn, dict(arguments))
        return True

    # The rest of the session through the SDK

    def _feed(self, sink, pending):
        try:
            while True:
                if self.running:
                    for line in pending.splitlines():
                        if b"notifications/cancelled" in line:
                            try:
                                self._cancel(_decode(line.decode()))
                            except (ValueError, AttributeError):
                                pass
                view = memoryview(pending)
                while view:
                    view = view[os.write(sink, view):]
                pending = os.read(self.wire_in, 65536)
                if not pending:
                    break
                while self.running and not pending.endswith(b"\n"):
                    more = os.read(self.wire_in, 65536)
                    if not more:
                        break
                    pending += more
        except OSError:
            pass
        finally:
            self.finish()
            os.close(sink)

    def _drain(self, source, skip):
        with open(source, "rb") as replies:
            for line in replies:
                if line == _END:
                    return
                if skip:  # The client already has the reply to initialize.
                    skip = False
                    continue
                try:
                    self.write(line)
                except OSError:
                    return

    def hand_over(self, pending):
        """Let the unmodified SDK transport serve descriptors 0 and 1 for the rest."""
        requests, sink = os.pipe()
        source, replies = os.pipe()
        saved = os.dup(0), os.dup(1)
        os.dup2(requests, 0)
        os.dup2(replies, 1)
        os.close(requests)
        os.close(replies)
        drain = threading.Thread(target=self._drain, args=(source, bool(self.handshake)), daemon=True)
        drain.start()
        pending = b"".join(self.handshake) + pending
        threading.Thread(target=self._feed, args=(sink, pending), daemon=True).start()
        try:
            self.worker.mcp.run(transport="stdio")
        finally:
            sys.stdout.flush()
            os.write(1, _END)
            drain.join()
            for fd, original in enumerate(saved):
                os.dup2(original, fd)
                os.close(original)

    def serve(self):
        buffer = b""
        while True:
            data = os.read(self.wire_in, 65536)
            if not data:
                if buffer and not self.handle(buffer):
                    return self.hand_over(buffer)
                return self.finish()
            start, buffer = len(buffer), buffer + data
            # Search only the new bytes, so that a long line stays linear.
            while (end := buffer.find(b"\n", start)) >= 0:
                if not self.handle(buffer[:end + 1]):
                    return self.hand_over(buffer)
                buffer, start = buffer[end + 1:], 0


_END = b"\0end of session\n"


class _WindowsSession(_Session):
    def _submit(self, *job):
        # Keep dispatch on the reader thread. Restore the SDK's normal async
        # behavior before a later message can transfer control to it.
        self.turn.acquire()
        try:
            self._run(*job)
        finally:
            del self.worker._job.call


def serve(worker):
    from . import mcp_catalog as catalog

    if (
        os.name not in ("posix", "nt") or not _installed(catalog.VERSIONS)
        or (compatible := _compatible_catalog(worker, catalog)) is None
        or sys.stdin is None or sys.stdout is None or sys.stderr is None
        or [f.fileno() for f in (sys.stdin, sys.stdout)] != [0, 1]
    ):
        worker.mcp.run(transport="stdio")
        return
    session = _WindowsSession if os.name == "nt" else _Session
    sys.stdout.flush()
    null = os.open(os.devnull, os.O_RDONLY)
    wire_in, wire_out = _divert(0, null), _divert(1, 2)
    os.close(null)
    try:
        session(worker, compatible, wire_in, wire_out).serve()
    finally:
        os.dup2(wire_in, 0)
        os.dup2(wire_out, 1)
        if os.name == "nt":
            os.close(wire_in)
            os.close(wire_out)


def _refresh_catalog():
    """Record the installed SDK's replies."""
    import subprocess
    from importlib.metadata import version
    from pathlib import Path

    from . import mcp_server

    code = "from frugal_llm_forge import mcp_server; mcp_server.mcp.run('stdio')"
    initialize, lists = {}, {}
    for protocol in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"):
        params = {"protocolVersion": protocol, "capabilities": {}, "clientInfo": {"name": "x", "version": "1"}}
        messages = (
            {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": params},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            *({"jsonrpc": "2.0", "id": 0, "method": method} for method in _LISTS),
        )
        flags = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)} if os.name == "nt" else {}
        with subprocess.Popen([sys.executable, "-c", code], stdin=-1, stdout=-1, **flags) as server:
            replies = []
            for message in messages:
                server.stdin.write(_encode(message))
                server.stdin.flush()
                if "id" in message:
                    replies.append(server.stdout.readline().decode())
        prefix = '{"jsonrpc":"2.0","id":0,"result":'
        if not all(r.startswith(prefix) and r.endswith("}\n") for r in replies):
            raise SystemExit("Unexpected SDK reply. The catalog was not changed.")
        initialize[protocol], *listings = (r[len(prefix):-2] for r in replies)
        current = dict(zip(_LISTS, listings))
        if lists and lists != current:
            raise SystemExit("A list depends on the protocol version. The catalog was not changed.")
        lists = current
    values = {
        "VERSIONS": {name: version(name) for name in ("mcp", "mcp_types")},
        "SIGNATURE": signature(mcp_server),
        "INITIALIZE": initialize,
        "LISTS": lists,
    }
    lines = ['"""Generated by `python -m frugal_llm_forge.mcp_fast`. Do not edit."""\n']
    lines += [f"{name} = {value!r}" for name, value in values.items()]
    Path(__file__).with_name("mcp_catalog.py").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    _refresh_catalog()
