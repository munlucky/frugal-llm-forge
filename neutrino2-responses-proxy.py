#!/opt/homebrew/bin/python3.11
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
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

_FERMION_DIR = str(Path("~/.fermion").expanduser())
if _FERMION_DIR not in sys.path:
    sys.path.insert(0, _FERMION_DIR)
import neutrino2_lifecycle as _lifecycle

UPSTREAM_HOST = os.environ.get("NEUTRINO2_UPSTREAM_HOST", "127.0.0.1")
UPSTREAM_PORT = int(os.environ.get("NEUTRINO2_UPSTREAM_PORT", "8000"))


def rewrite_request_body(body: dict[str, Any]) -> tuple[dict[str, Any], dict[str, tuple[str, str]]]:
    flat_to_ns: dict[str, tuple[str, str]] = {}

    tools = body.get("tools")
    if isinstance(tools, list):
        flat_tools: list[dict[str, Any]] = []
        for tool in tools:
            if not isinstance(tool, dict):
                continue
            ttype = tool.get("type")
            if ttype == "function":
                flat_tools.append(tool)
            elif ttype == "namespace" and isinstance(tool.get("tools"), list):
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
        body["tools"] = flat_tools

    # Flatten tool_choice if targeting a namespaced tool
    tc = body.get("tool_choice")
    if isinstance(tc, dict) and tc.get("type") == "function" and tc.get("namespace"):
        ns = str(tc["namespace"])
        orig_name = str(tc.get("name") or "")
        body["tool_choice"] = {"type": "function", "name": f"{ns}__{orig_name}"}

    # Flatten multi-turn function_call items carrying `namespace`
    inp = body.get("input")
    if isinstance(inp, list):
        new_input = []
        for item in inp:
            if isinstance(item, dict) and item.get("type") == "function_call" and item.get("namespace"):
                cloned = dict(item)
                ns = str(cloned.pop("namespace"))
                orig_name = str(cloned.get("name") or "")
                flat_name = f"{ns}__{orig_name}"
                flat_to_ns.setdefault(flat_name, (ns, orig_name))
                cloned["name"] = flat_name
                new_input.append(cloned)
            else:
                new_input.append(item)
        body["input"] = new_input

    return body, flat_to_ns


def restore_namespaces(obj: Any, flat_to_ns: dict[str, tuple[str, str]]) -> Any:
    if not flat_to_ns:
        return obj
    if isinstance(obj, list):
        for item in obj:
            restore_namespaces(item, flat_to_ns)
    elif isinstance(obj, dict):
        if obj.get("type") == "function_call":
            name = obj.get("name")
            if isinstance(name, str) and name in flat_to_ns:
                ns, orig = flat_to_ns[name]
                obj["namespace"] = ns
                obj["name"] = orig
        for val in obj.values():
            if isinstance(val, (dict, list)):
                restore_namespaces(val, flat_to_ns)
    return obj


class ProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _forward(self, method: str) -> None:
        path = self.path
        parsed_path = urlsplit(path).path

        # Auto-wake local Neutrino-2 on demand whenever Codex sends API traffic
        if UPSTREAM_HOST in ("127.0.0.1", "localhost") and UPSTREAM_PORT == 8000 and parsed_path.startswith("/v1/"):
            try:
                _lifecycle.ensure_running()
            except Exception as exc:
                err = json.dumps({"error": {"message": f"failed to auto-start neutrino-2: {exc}"}}).encode("utf-8")
                self.send_response(503)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(err)
                return

        content_len = int(self.headers.get("Content-Length", "0") or "0")
        raw_body = self.rfile.read(content_len) if content_len > 0 else b""

        flat_to_ns: dict[str, tuple[str, str]] = {}
        is_responses = method == "POST" and parsed_path.rstrip("/") == "/v1/responses"
        if is_responses and raw_body:
            try:
                parsed = json.loads(raw_body.decode("utf-8"))
                if isinstance(parsed, dict):
                    parsed, flat_to_ns = rewrite_request_body(parsed)
                    raw_body = json.dumps(parsed, ensure_ascii=False).encode("utf-8")
            except Exception as exc:
                err = json.dumps({"error": {"message": f"proxy parse error: {exc}"}}).encode("utf-8")
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return

        fwd_headers: dict[str, str] = {}
        for k, v in self.headers.items():
            kl = k.lower()
            if kl in ("host", "content-length", "connection", "transfer-encoding", "accept-encoding"):
                continue
            fwd_headers[k] = v
        fwd_headers["Host"] = f"{UPSTREAM_HOST}:{UPSTREAM_PORT}"
        if raw_body or method in ("POST", "PUT", "PATCH"):
            fwd_headers["Content-Length"] = str(len(raw_body))

        conn = http.client.HTTPConnection(UPSTREAM_HOST, UPSTREAM_PORT, timeout=600)
        try:
            conn.request(method, path, body=raw_body if raw_body else None, headers=fwd_headers)
            resp = conn.getresponse()
            ctype = resp.getheader("Content-Type", "")
            is_sse = "text/event-stream" in ctype.lower()

            if is_sse:
                self.send_response(resp.status)
                for k, v in resp.getheaders():
                    kl = k.lower()
                    if kl in ("content-length", "transfer-encoding", "connection"):
                        continue
                    self.send_header(k, v)
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()

                while True:
                    line = resp.readline()
                    if not line:
                        break
                    if is_responses and flat_to_ns and line.startswith(b"data: "):
                        payload_bytes = line[6:].strip()
                        if payload_bytes and payload_bytes != b"[DONE]":
                            try:
                                ev = json.loads(payload_bytes.decode("utf-8"))
                                restore_namespaces(ev, flat_to_ns)
                                line = b"data: " + json.dumps(ev, ensure_ascii=False).encode("utf-8") + b"\n"
                            except Exception:
                                pass
                    self.wfile.write(line)
                    self.wfile.flush()
            else:
                data = resp.read()
                if is_responses and flat_to_ns and "application/json" in ctype.lower() and data:
                    try:
                        obj = json.loads(data.decode("utf-8"))
                        restore_namespaces(obj, flat_to_ns)
                        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                    except Exception:
                        pass
                self.send_response(resp.status)
                for k, v in resp.getheaders():
                    kl = k.lower()
                    if kl in ("content-length", "transfer-encoding", "connection"):
                        continue
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Connection", "close")
                self.end_headers()
                if data:
                    self.wfile.write(data)
        except Exception as exc:
            err = json.dumps({"error": {"message": f"upstream neutrino-2 error: {exc}"}}).encode("utf-8")
            self.send_response(502)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(err)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(err)
        finally:
            conn.close()
            if parsed_path.startswith("/v1/"):
                _lifecycle.touch_activity()

    def do_GET(self) -> None:
        if urlsplit(self.path).path == "/_proxy_health":
            payload = json.dumps({"status": "ok", "proxy": "neutrino2-responses-proxy", "upstream": f"http://{UPSTREAM_HOST}:{UPSTREAM_PORT}"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
            return
        self._forward("GET")

    def do_POST(self) -> None:
        self._forward("POST")

    def do_DELETE(self) -> None:
        self._forward("DELETE")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8001)
    args = ap.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), ProxyHandler)
    server.daemon_threads = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
