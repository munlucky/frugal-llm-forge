"""
Lightweight local Responses API compatibility proxy for Codex CLI (v0.180+) -> Fermion Neutrino-2.

Codex CLI v0.180+ emits OpenAI Responses API `type: "namespace"` tool wrappers
(both for built-in tools like `message_user` and for MCP servers), whereas
Fermion v0.3.46 `/v1/responses` only accepts flat `type: "function"` tools.

This proxy listens on 127.0.0.1:8001 and forwards to 127.0.0.1:8000:
- Flattens `type: "namespace"` tools -> `type: "function"` (`<ns>__<name>`)
- Drops unsupported non-function tool types (e.g. `web_search`)
- Flattens `function_call` items with `namespace` in `input` history
- Restores `namespace` + original `name` on outgoing `function_call` items in both JSON and SSE streams
- Passes through `/health`, `/v1/models`, `/v1/chat/completions`, etc. transparently
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from queue import Empty, Full, LifoQueue
from typing import Any
from urllib.parse import urlsplit

import msgspec

from . import lifecycle as _lifecycle

UPSTREAM = urlsplit(_lifecycle.BASE_URL)
UPSTREAM_HOST = UPSTREAM.hostname
UPSTREAM_PORT = UPSTREAM.port or (443 if UPSTREAM.scheme == "https" else 80)

def rewrite_request_body(body: dict[str, Any]) -> tuple[dict[str, Any], dict[str, tuple[str, str]]]:
    flat_to_ns: dict[str, tuple[str, str]] = {}

    tools = body.get("tools")
    if isinstance(tools, list):
        flat_tools: list[dict[str, Any]] = []
        changed = False
        for tool in tools:
            if not isinstance(tool, dict):
                changed = True
                continue
            ttype = tool.get("type")
            if ttype == "function":
                flat_tools.append(tool)
                continue
            changed = True
            if ttype == "namespace" and isinstance(tool.get("tools"), list):
                ns = str(tool.get("name") or "")
                for sub in tool["tools"]:
                    if not isinstance(sub, dict) or sub.get("type") != "function":
                        continue
                    orig_name = str(sub.get("name") or "")
                    if not orig_name:
                        continue
                    flat_name = f"{ns}__{orig_name}" if ns else orig_name
                    if ns:
                        flat_to_ns[flat_name] = (ns, orig_name)
                    flat_entry: dict[str, Any] = {
                        "type": "function",
                        "name": flat_name,
                    }
                    if "description" in sub and sub["description"] is not None:
                        flat_entry["description"] = sub["description"]
                    if "parameters" in sub and sub["parameters"] is not None:
                        flat_entry["parameters"] = sub["parameters"]
                    flat_tools.append(flat_entry)
            # Unsupported non-function tools (e.g. web_search) are safely omitted.
        if changed or len(flat_tools) != len(tools):
            body["tools"] = flat_tools

    # Flatten tool_choice if targeting a namespaced tool
    tc = body.get("tool_choice")
    if isinstance(tc, dict) and tc.get("type") == "function" and tc.get("namespace"):
        ns = str(tc["namespace"])
        orig_name = str(tc.get("name") or "")
        flat_to_ns.setdefault(f"{ns}__{orig_name}", (ns, orig_name))
        body["tool_choice"] = {"type": "function", "name": f"{ns}__{orig_name}"}

    # Flatten multi-turn function_call items carrying `namespace`
    inp = body.get("input")
    if isinstance(inp, list):
        new_input = None
        for index, item in enumerate(inp):
            if isinstance(item, dict) and item.get("type") == "function_call" and item.get("namespace"):
                cloned = dict(item)
                ns = str(cloned.pop("namespace"))
                orig_name = str(cloned.get("name") or "")
                flat_name = f"{ns}__{orig_name}"
                flat_to_ns.setdefault(flat_name, (ns, orig_name))
                cloned["name"] = flat_name
                if new_input is None:
                    new_input = inp.copy()
                new_input[index] = cloned
        if new_input is not None:
            body["input"] = new_input

    return body, flat_to_ns


def _decode(data):
    try:
        return msgspec.json.decode(data), _encode
    except msgspec.DecodeError:
        # Preserve UTF-16/32, BOM and escaped lone surrogate support.
        return json.loads(data), _stdlib_encode


def _encode(obj):
    try:
        return msgspec.json.encode(obj)
    except UnicodeEncodeError:
        return _stdlib_encode(obj)


def _stdlib_encode(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8", "backslashreplace")


def _rewrite_bytes(raw):
    parsed, encode = _decode(raw)
    if isinstance(parsed, dict):
        tools = parsed.get("tools")
        parsed, mapping = rewrite_request_body(parsed)
        if mapping or tools is not parsed.get("tools"):
            return encode(parsed), mapping
    return raw, {}


# Cached mappings are read-only during restoration. Bypass large prompts.
_cached_rewrite = lru_cache(maxsize=8)(_rewrite_bytes)


def _restore_json(data: bytes, mapping: dict[str, tuple[str, str]]) -> bytes:
    if not mapping or not _may_call(data):
        return data
    try:
        obj, encode = _decode(data)
    except ValueError:
        return data
    return encode(obj) if _restore_tree(obj, mapping) else data


def _restore_call(item, mapping):
    if item.get("type") == "function_call":
        name = item.get("name")
        pair = mapping.get(name) if isinstance(name, str) else None
        if pair:
            item["namespace"], item["name"] = pair
            return True
    return False


def _restore_tree(obj, mapping):
    if isinstance(obj, dict):
        changed = _restore_call(obj, mapping)
        values = obj.values()
    elif isinstance(obj, list):
        changed = False
        values = obj
    else:
        return False
    for value in values:
        if isinstance(value, (dict, list)) and _restore_tree(value, mapping):
            changed = True
    return changed


def restore_namespaces(obj: Any, flat_to_ns: dict[str, tuple[str, str]]) -> Any:
    if flat_to_ns:
        _restore_tree(obj, flat_to_ns)
    return obj


_idle_connections = LifoQueue(maxsize=8)


class _WakeError(RuntimeError):
    pass


def _exchange(method, path, body, headers, local):
    connection = http.client.HTTPSConnection if UPSTREAM.scheme == "https" else http.client.HTTPConnection
    key = (UPSTREAM_HOST, UPSTREAM_PORT, connection, local)
    try:
        previous, conn = _idle_connections.get_nowait()
    except Empty:
        conn = None
    else:
        _idle_connections.task_done()
        if previous != key:
            conn.close()
            conn = None
    for attempt in range(2):
        if conn is None:
            if local:
                try:
                    _lifecycle.ensure_running()
                except (OSError, RuntimeError) as exc:
                    raise _WakeError(str(exc)) from exc
            conn = connection(UPSTREAM_HOST, UPSTREAM_PORT, timeout=600)
        try:
            conn.request(method, path, body=body or None, headers=headers)
            resp = conn.getresponse()
            if local and not attempt and resp.status in (502, 503, 504):
                resp.close()
                conn.close()
                conn = None
                continue
            ctype = resp.getheader("Content-Type", "").lower()
            data = None if "text/event-stream" in ctype else resp.read()
            return key, conn, resp, ctype, data
        except (OSError, http.client.HTTPException) as exc:
            conn.close()
            conn = None
            # The server may still be generating after a timeout. Never submit it twice.
            if attempt or isinstance(exc, TimeoutError):
                raise


def _may_call(data):
    # Single-byte searches use memchr. Avoid a full substring scan on
    # every ordinary text delta, including those without any escapes.
    return (
        (b"f" in data and b'"function_call"' in data)
        or (b"\\" in data and b"\\u" in data)
        or b"\0" in data
    )


# A blank line terminates an event. Never treat the two halves of CRLF
# as separate line breaks.
_EVENT_END = re.compile(rb"(?:\r\n|\n|\r(?!\n))(?:\r\n|\n|\r(?!\n))")
_FIELD_END = re.compile(rb"\r\n|\r|\n")


def _restore_event(event, mapping):
    # Fast path for a single data field, optionally following an event name.
    if b"\r" not in event:
        start = event.find(b"\n") + 1 if event.startswith(b"event:") else 0
        if event.startswith(b"data:", start) and event.find(b"\n", start) < 0:
            payload = event[start + 5:].removeprefix(b" ")
            restored = _restore_json(payload, mapping)
            return event if restored is payload else event[:start] + b"data: " + restored
    fields = _FIELD_END.split(event)
    indices = [i for i, field in enumerate(fields) if field.startswith(b"data:")]
    if indices:
        payload = b"\n".join(fields[i][5:].removeprefix(b" ") for i in indices)
        restored = _restore_json(payload, mapping)
        if restored is not payload:
            fields[indices[0]] = b"data: " + restored
            for i in reversed(indices[1:]):
                del fields[i]
            return b"\n".join(fields)
    return event


def _restore_events(block, mapping):
    if not _may_call(block):
        return block
    block = bytes(block)
    separator = b"\n\n"
    if b"\r" in block:
        stripped = block.replace(b"\r\n", b"")
        separator = None if b"\r" in stripped or b"\n" in stripped else b"\r\n\r\n"
    if separator:
        # Jump between candidate events instead of copying every text delta.
        start = 0
        output = bytearray()
        token = b'"function_call"'
        call = block.find(token)
        escape = block.find(b"\\u") if b"\\" in block else -1
        while call >= 0 or escape >= 0:
            pos = call if escape < 0 or 0 <= call < escape else escape
            left = block.rfind(separator, start, pos)
            left = start if left < 0 else left + len(separator)
            right = block.find(separator, pos)
            if right < 0:
                right = len(block)
            output.extend(block[start:left])
            output.extend(_restore_event(block[left:right], mapping))
            start = right
            if 0 <= call < right:
                call = block.find(token, start)
            if 0 <= escape < right:
                escape = block.find(b"\\u", start)
        output.extend(block[start:])
        return bytes(output)
    output = bytearray()
    start = 0
    for boundary in _EVENT_END.finditer(block):
        event = block[start:boundary.start()]
        output.extend(_restore_event(event, mapping) if _may_call(event) else event)
        output.extend(boundary[0])
        start = boundary.end()
    output.extend(block[start:])
    return bytes(output)


def _forward_sse(resp, write, mapping):
    # HTTPResponse.read1 returns buffered bytes or one transport read, even
    # when the producer pauses mid-stream. Line-only adapters still work.
    read1 = getattr(type(resp), "read1", None)
    pending = bytearray()
    while True:
        chunk = read1(resp, 65536) if read1 else resp.readline()
        if not chunk:
            if pending:
                write(_restore_event(bytes(pending), mapping))
            return
        if not mapping:
            write(chunk)
            continue

        if not pending and chunk.endswith((b"\n\n", b"\n\r\n")):
            write(_restore_events(chunk, mapping))
            continue

        # Search only new bytes plus the possible split delimiter. Keep just
        # the unfinished event across reads, never a backlog of ready events.
        offset = max(0, len(pending) - 3)
        if pending:
            pending.extend(chunk)
            chunk = pending
        # Every pair of SSE line endings contains LF-LF, LF-CR or
        # CR-CR. Include the final LF when the second ending is CRLF.
        # Bound each reverse search by the best boundary found so far.
        # In particular, avoid two unsuccessful whole-block scans on CRLF.
        if chunk.find(b"\r", offset) >= 0:
            last = chunk.rfind(b"\n\r", offset)
            last = max(last, chunk.rfind(b"\r\r", max(offset, last + 1)))
            offset = max(offset, last + 1)
            last = max(last, chunk.rfind(b"\n\n", offset))
        else:
            last = chunk.rfind(b"\n\n", offset)
        end = last + 2 if last >= 0 else 0
        if end and chunk[end - 1:end + 1] == b"\r\n":
            end += 1
        if not end:
            if not pending:
                pending.extend(chunk)
            continue
        block = chunk if end == len(chunk) else chunk[:end]
        pending = bytearray(chunk[end:])
        write(_restore_events(block, mapping))


class ProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    # BaseHTTPRequestHandler flushes at request completion. Explicitly
    # flush streaming headers and each available batch before the next read.
    wbufsize = 65536
    disable_nagle_algorithm = True

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _forward(self, method: str) -> None:
        path = self.path
        parsed_path = path if path == "/v1/responses" else urlsplit(path).path

        local = (
            UPSTREAM_HOST in ("127.0.0.1", "localhost")
            and _lifecycle.MANAGED and UPSTREAM_PORT == _lifecycle.PORT
            and parsed_path.startswith("/v1/")
        )

        content_len = int(self.headers.get("Content-Length", "0") or "0")
        raw_body = self.rfile.read(content_len) if content_len > 0 else b""

        flat_to_ns: dict[str, tuple[str, str]] = {}
        is_responses = method == "POST" and parsed_path.rstrip("/") == "/v1/responses"
        if is_responses and raw_body:
            try:
                rewrite = _cached_rewrite if len(raw_body) <= 512 * 1024 else _rewrite_bytes
                raw_body, flat_to_ns = rewrite(raw_body)
            except ValueError as exc:
                err = json.dumps({"error": {"message": f"proxy parse error: {exc}"}}).encode("utf-8")
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return

        if parsed_path.startswith("/v1/"):
            path = UPSTREAM.path.rstrip("/") + path[3:]
        api_key = os.getenv("FRUGAL_LLM_API_KEY")
        fwd_headers: dict[str, str] = {}
        for k, v in self.headers.items():
            kl = k.lower()
            if kl == "authorization" and (api_key or not local):
                continue
            if kl in {"host", "content-length", "connection", "transfer-encoding", "accept-encoding"}:
                continue
            fwd_headers[k] = v
        if api_key:
            fwd_headers["Authorization"] = f"Bearer {api_key}"
        fwd_headers["Host"] = f"{UPSTREAM_HOST}:{UPSTREAM_PORT}"
        if raw_body or method in ("POST", "PUT", "PATCH"):
            fwd_headers["Content-Length"] = str(len(raw_body))

        conn = None
        started = False
        try:
            key, conn, resp, ctype, data = _exchange(method, path, raw_body, fwd_headers, local)
            if data and is_responses and flat_to_ns and "application/json" in ctype:
                data = _restore_json(data, flat_to_ns)
            started = True
            self.send_response(resp.status)
            for k, v in resp.getheaders():
                if k.lower() not in {"content-length", "transfer-encoding", "connection"}:
                    self.send_header(k, v)
            if data is None:
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()

                output = self.wfile
                output.flush()

                def send_chunk(chunk):
                    output.write(chunk)
                    output.flush()

                _forward_sse(resp, send_chunk, flat_to_ns)
            else:
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if data:
                    self.wfile.write(data)
            # Only a completely consumed, persistent response can be reused.
            if getattr(resp, "will_close", True) is False:
                try:
                    _idle_connections.put_nowait((key, conn))
                    conn = None
                except Full:
                    pass
        except (OSError, http.client.HTTPException, _WakeError) as exc:
            if started:
                self.close_connection = True
                return
            wake = isinstance(exc, _WakeError)
            prefix = "failed to auto-start backend" if wake else "upstream backend error"
            err = json.dumps({"error": {"message": f"{prefix}: {exc}"}}).encode("utf-8")
            self.send_response(503 if wake else 502)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(err)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(err)
        finally:
            if conn is not None:
                conn.close()
            if parsed_path.startswith("/v1/"):
                _lifecycle.touch_activity()

    def do_GET(self) -> None:
        if urlsplit(self.path).path == "/_proxy_health":
            payload = json.dumps(
                {
                    "status": "ok",
                    "proxy": "frugal-responses-proxy",
                    "upstream": f"{UPSTREAM.scheme}://{UPSTREAM_HOST}:{UPSTREAM_PORT}",
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        self._forward("GET")

    def do_POST(self) -> None:
        self._forward("POST")

    def do_DELETE(self) -> None:
        self._forward("DELETE")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8001)
    args = ap.parse_args(argv)
    server = ThreadingHTTPServer((args.host, args.port), ProxyHandler)
    server.daemon_threads = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
