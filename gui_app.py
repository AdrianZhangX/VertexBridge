#!/usr/bin/env python3
"""
VertexBridge — 跨平台 Vertex AI → OpenAI 格式转换代理（高清 Web GUI，零第三方依赖）
支持 macOS / Windows / Linux 双击打开，彻底规避旧版 Tk 黑屏问题。
"""

from __future__ import annotations

import argparse
import collections
import datetime
import json
import secrets
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional

_BASE_DIR = Path(__file__).resolve().parent
if str(_BASE_DIR) not in sys.path:
    sys.path.insert(0, str(_BASE_DIR))

from converter import (
    openai_to_vertex_request,
    vertex_stream_chunk_to_openai,
    vertex_to_openai_response,
)
from vertex_auth import VertexAuthManager, build_opener, build_vertex_url


DEFAULT_MODELS: List[str] = [
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "gemini-4-neon",
    "gemini-4-carbon",
]


def get_lan_ip() -> str:
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127."):
                return ip
    except Exception:
        pass
    return "localhost"


class AppState:
    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.config_path = base_dir / "config.json"
        self.ui_path = base_dir / "ui.html"
        self.lock = threading.Lock()
        self.auth = VertexAuthManager()
        self.logs: Deque[Dict[str, Any]] = collections.deque(maxlen=200)
        self.started_at = time.time()
        self.total_requests = 0
        self.total_errors = 0
        self.config: Dict[str, Any] = self._load_config()

    def _default_config(self) -> Dict[str, Any]:
        return {
            "auth_mode": "express_api_key",
            "vertex_api_key": "",
            "service_account_json": "",
            "bearer_token": "",
            "project_id": "",
            "location": "global",
            "proxy_api_key": f"vb-local-{secrets.token_hex(12)}",
            "require_proxy_key": False,
            "listen_scope": "local",
            "port": 8787,
            "upstream_proxy": "",
            "models": list(DEFAULT_MODELS),
            "default_model": "gemini-4-hydrogen",
        }

    def _load_config(self) -> Dict[str, Any]:
        cfg = self._default_config()
        if self.config_path.exists():
            try:
                saved = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    cfg.update(saved)
            except Exception:
                pass
        else:
            self._write_config_file(cfg)
        return cfg

    def _write_config_file(self, cfg: Dict[str, Any]) -> None:
        try:
            self.config_path.write_text(
                json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        except Exception:
            pass

    def get_config(self) -> Dict[str, Any]:
        with self.lock:
            return json.loads(json.dumps(self.config))

    def update_config(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        allowed_keys = {
            "auth_mode",
            "vertex_api_key",
            "service_account_json",
            "bearer_token",
            "project_id",
            "location",
            "proxy_api_key",
            "require_proxy_key",
            "listen_scope",
            "port",
            "upstream_proxy",
            "models",
            "default_model",
        }
        with self.lock:
            for k, v in updates.items():
                if k not in allowed_keys:
                    continue
                if k == "port":
                    try:
                        p = int(v)
                        if 1024 <= p <= 65535:
                            self.config[k] = p
                    except (TypeError, ValueError):
                        pass
                elif k == "listen_scope":
                    self.config[k] = "lan" if v == "lan" else "local"
                elif k == "models" and isinstance(v, list):
                    cleaned = [str(m).strip() for m in v if str(m).strip()]
                    if cleaned:
                        self.config[k] = cleaned
                else:
                    self.config[k] = v

            if (
                self.config.get("auth_mode") == "service_account"
                and self.config.get("service_account_json")
                and not self.config.get("project_id")
            ):
                try:
                    sa = json.loads(self.config["service_account_json"])
                    if sa.get("project_id"):
                        self.config["project_id"] = sa["project_id"]
                except Exception:
                    pass

            self._write_config_file(self.config)
            self.auth.invalidate()
            return json.loads(json.dumps(self.config))

    def add_log(
        self,
        model: str,
        stream: bool,
        status: int,
        latency_ms: int,
        usage: Optional[Dict[str, int]] = None,
        error: str = "",
        client_ip: str = "",
    ) -> None:
        entry = {
            "id": uuid.uuid4().hex[:8],
            "time": datetime.datetime.now().strftime("%H:%M:%S"),
            "model": model,
            "stream": stream,
            "status": status,
            "latency_ms": latency_ms,
            "tokens": usage.get("total_tokens", 0) if usage else 0,
            "error": error[:240] if error else "",
            "client_ip": client_ip,
        }
        with self.lock:
            self.total_requests += 1
            if status >= 400:
                self.total_errors += 1
            self.logs.appendleft(entry)

    def clear_logs(self) -> None:
        with self.lock:
            self.logs.clear()

    def get_logs(self) -> List[Dict[str, Any]]:
        with self.lock:
            return list(self.logs)


def make_handler_class(state: AppState, active_scope: str):
    class ProxyHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            pass

        def _send_cors_headers(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header(
                "Access-Control-Allow-Headers",
                "Authorization, Content-Type, X-Requested-With, x-api-key",
            )

        def _send_json(self, status: int, data: Any) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._send_cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_openai_error(
            self, status: int, message: str, err_type: str = "api_error"
        ) -> None:
            self._send_json(
                status,
                {"error": {"message": message, "type": err_type, "code": status}},
            )

        def _read_json_body(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def _check_proxy_auth(self, cfg: Dict[str, Any]) -> bool:
            if not cfg.get("require_proxy_key"):
                return True
            expected = (cfg.get("proxy_api_key") or "").strip()
            if not expected:
                return True
            auth_header = (self.headers.get("Authorization") or "").strip()
            token = ""
            if auth_header.lower().startswith("bearer "):
                token = auth_header[7:].strip()
            elif self.headers.get("x-api-key"):
                token = self.headers.get("x-api-key", "").strip()
            return secrets.compare_digest(token, expected)

        def do_OPTIONS(self) -> None:
            self.send_response(204)
            self._send_cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]

            if path in ("/", "/index.html"):
                if state.ui_path.exists():
                    html = state.ui_path.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(html)))
                    self.end_headers()
                    self.wfile.write(html)
                else:
                    self._send_json(404, {"error": "ui.html not found"})
                return

            if path in ("/v1/models", "/models"):
                cfg = state.get_config()
                if not self._check_proxy_auth(cfg):
                    self._send_openai_error(
                        401, "Invalid local proxy API key.", "authentication_error"
                    )
                    return
                now = int(time.time())
                models = cfg.get("models") or DEFAULT_MODELS
                self._send_json(
                    200,
                    {
                        "object": "list",
                        "data": [
                            {
                                "id": m,
                                "object": "model",
                                "created": now,
                                "owned_by": "google-vertex-ai",
                            }
                            for m in models
                        ],
                    },
                )
                return

            if path == "/api/config":
                self._send_json(200, state.get_config())
                return

            if path == "/api/logs":
                self._send_json(200, {"logs": state.get_logs()})
                return

            if path == "/api/status":
                cfg = state.get_config()
                bind_port = self.server.server_address[1]
                lan_ip = get_lan_ip()
                lan_enabled = active_scope == "lan"
                self._send_json(
                    200,
                    {
                        "running": True,
                        "bind_port": bind_port,
                        "local_base_url": f"http://localhost:{bind_port}/v1",
                        "lan_base_url": f"http://{lan_ip}:{bind_port}/v1",
                        "lan_gui_url": f"http://{lan_ip}:{bind_port}",
                        "lan_enabled": lan_enabled,
                        "uptime_seconds": int(time.time() - state.started_at),
                        "total_requests": state.total_requests,
                        "total_errors": state.total_errors,
                        "auth_mode": cfg.get("auth_mode", "express_api_key"),
                        "needs_restart": (
                            cfg.get("listen_scope", "local") != active_scope
                            or int(cfg.get("port", 8787)) != int(bind_port)
                        ),
                    },
                )
                return

            self._send_openai_error(404, f"Unknown endpoint: {path}", "not_found")

        def do_POST(self) -> None:
            path = self.path.split("?", 1)[0]

            if path == "/api/config":
                try:
                    updated = state.update_config(self._read_json_body())
                    self._send_json(200, {"ok": True, "config": updated})
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path == "/api/logs/clear":
                state.clear_logs()
                self._send_json(200, {"ok": True})
                return

            if path == "/api/shutdown":
                self._send_json(200, {"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return

            if path == "/api/test":
                self._handle_gui_test()
                return

            if path in ("/v1/chat/completions", "/chat/completions"):
                self._handle_chat_completions()
                return

            self._send_openai_error(404, f"Unknown endpoint: {path}", "not_found")

        def _handle_gui_test(self) -> None:
            start = time.time()
            try:
                body = self._read_json_body()
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": f"无效请求体: {exc}"})
                return

            cfg = state.get_config()
            model = (
                body.get("model")
                or cfg.get("default_model")
                or (cfg.get("models") or DEFAULT_MODELS)[0]
            )
            prompt = body.get("prompt") or "请用一句话回复：Vertex AI 转 OpenAI 代理已连通。"
            openai_req = {
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
                "max_tokens": 256,
            }
            try:
                result, usage = self._execute_non_streaming(cfg, model, openai_req)
                latency = int((time.time() - start) * 1000)
                msg = (result.get("choices") or [{}])[0].get("message", {})
                state.add_log(model, False, 200, latency, usage=usage, client_ip="GUI测试")
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "model": model,
                        "latency_ms": latency,
                        "reply": msg.get("content", ""),
                        "reasoning": msg.get("reasoning_content", ""),
                        "usage": usage,
                    },
                )
            except Exception as exc:
                latency = int((time.time() - start) * 1000)
                state.add_log(model, False, 500, latency, error=str(exc), client_ip="GUI测试")
                self._send_json(
                    200,
                    {"ok": False, "model": model, "latency_ms": latency, "error": str(exc)},
                )

        def _execute_non_streaming(
            self, cfg: Dict[str, Any], model: str, openai_req: Dict[str, Any]
        ):
            headers = state.auth.get_auth_headers(cfg)
            headers["Content-Type"] = "application/json"
            url, protocol = build_vertex_url(cfg, model, stream=False)
            opener = build_opener(cfg.get("upstream_proxy", ""))

            if protocol == "vertex_openai":
                req_bytes = json.dumps(openai_req, ensure_ascii=False).encode("utf-8")
            else:
                req_bytes = json.dumps(
                    openai_to_vertex_request(openai_req), ensure_ascii=False
                ).encode("utf-8")

            req = urllib.request.Request(url, data=req_bytes, headers=headers, method="POST")
            try:
                with opener.open(req, timeout=180) as resp:
                    raw = resp.read().decode("utf-8")
            except urllib.error.HTTPError as exc:
                err_text = exc.read().decode("utf-8", errors="replace")
                raise RuntimeError(f"Vertex AI HTTP {exc.code}: {err_text}") from exc
            except Exception as exc:
                raise RuntimeError(f"请求 Vertex AI 失败: {exc}") from exc

            data = json.loads(raw)
            if protocol == "vertex_openai":
                return data, data.get("usage")
            return vertex_to_openai_response(data, model)

        def _handle_chat_completions(self) -> None:
            start = time.time()
            cfg = state.get_config()
            client_ip = self.client_address[0] if self.client_address else ""

            if not self._check_proxy_auth(cfg):
                state.add_log("-", False, 401, 0, error="Unauthorized", client_ip=client_ip)
                self._send_openai_error(401, "Invalid local proxy API key.", "authentication_error")
                return

            try:
                openai_req = self._read_json_body()
            except Exception as exc:
                state.add_log("-", False, 400, 0, error=str(exc), client_ip=client_ip)
                self._send_openai_error(400, f"Invalid JSON body: {exc}", "invalid_request_error")
                return

            model = (
                (openai_req.get("model") or "").strip()
                or cfg.get("default_model")
                or "gemini-4-hydrogen"
            )
            stream = bool(openai_req.get("stream", False))

            if not stream:
                try:
                    result, usage = self._execute_non_streaming(cfg, model, openai_req)
                    latency = int((time.time() - start) * 1000)
                    state.add_log(model, False, 200, latency, usage=usage, client_ip=client_ip)
                    self._send_json(200, result)
                except Exception as exc:
                    latency = int((time.time() - start) * 1000)
                    state.add_log(model, False, 502, latency, error=str(exc), client_ip=client_ip)
                    self._send_openai_error(502, str(exc))
                return

            try:
                headers = state.auth.get_auth_headers(cfg)
                headers["Content-Type"] = "application/json"
                url, protocol = build_vertex_url(cfg, model, stream=True)
                opener = build_opener(cfg.get("upstream_proxy", ""))

                if protocol == "vertex_openai":
                    req_bytes = json.dumps(openai_req, ensure_ascii=False).encode("utf-8")
                else:
                    req_bytes = json.dumps(
                        openai_to_vertex_request(openai_req), ensure_ascii=False
                    ).encode("utf-8")

                req = urllib.request.Request(url, data=req_bytes, headers=headers, method="POST")
                resp = opener.open(req, timeout=180)
            except urllib.error.HTTPError as exc:
                err_text = exc.read().decode("utf-8", errors="replace")
                latency = int((time.time() - start) * 1000)
                state.add_log(model, True, exc.code, latency, error=err_text, client_ip=client_ip)
                self._send_openai_error(exc.code, f"Vertex AI HTTP {exc.code}: {err_text}")
                return
            except Exception as exc:
                latency = int((time.time() - start) * 1000)
                state.add_log(model, True, 502, latency, error=str(exc), client_ip=client_ip)
                self._send_openai_error(502, str(exc))
                return

            self.send_response(200)
            self._send_cors_headers()
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

            completion_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"
            created = int(time.time())
            sent_role = False
            tool_index_offset = 0
            last_usage: Optional[Dict[str, int]] = None
            include_usage = bool(
                (openai_req.get("stream_options") or {}).get("include_usage", False)
            )

            try:
                with resp:
                    for raw_line in resp:
                        line = raw_line.decode("utf-8", errors="replace").strip()
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if not data_str:
                            continue
                        if data_str == "[DONE]":
                            break

                        if protocol == "vertex_openai":
                            self.wfile.write(f"data: {data_str}\n\n".encode("utf-8"))
                            self.wfile.flush()
                            continue

                        try:
                            vertex_chunk = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue

                        oa_chunk, sent_role, tool_index_offset, usage = (
                            vertex_stream_chunk_to_openai(
                                vertex_chunk,
                                model,
                                completion_id,
                                created,
                                sent_role,
                                tool_index_offset,
                            )
                        )
                        if usage:
                            last_usage = usage
                        if oa_chunk is not None:
                            self.wfile.write(
                                f"data: {json.dumps(oa_chunk, ensure_ascii=False)}\n\n".encode("utf-8")
                            )
                            self.wfile.flush()

                if include_usage and last_usage and protocol != "vertex_openai":
                    usage_chunk = {
                        "id": completion_id,
                        "object": "chat.completion.chunk",
                        "created": created,
                        "model": model,
                        "choices": [],
                        "usage": last_usage,
                    }
                    self.wfile.write(
                        f"data: {json.dumps(usage_chunk, ensure_ascii=False)}\n\n".encode("utf-8")
                    )

                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                latency = int((time.time() - start) * 1000)
                state.add_log(model, True, 200, latency, usage=last_usage, client_ip=client_ip)
            except (BrokenPipeError, ConnectionResetError):
                latency = int((time.time() - start) * 1000)
                state.add_log(model, True, 499, latency, usage=last_usage, error="Client disconnected", client_ip=client_ip)
            except Exception as exc:
                latency = int((time.time() - start) * 1000)
                state.add_log(model, True, 500, latency, usage=last_usage, error=str(exc), client_ip=client_ip)

    return ProxyHandler


def create_server(state: AppState) -> ThreadingHTTPServer:
    cfg = state.get_config()
    scope = cfg.get("listen_scope", "local")
    bind_host = "" if scope == "lan" else "localhost"
    port = int(cfg.get("port", 8787))
    ThreadingHTTPServer.allow_reuse_address = True
    return ThreadingHTTPServer((bind_host, port), make_handler_class(state, scope))


def _open_browser(url: str) -> None:
    if sys.platform == "darwin":
        try:
            import subprocess
            subprocess.Popen(["/usr/bin/open", url])
            return
        except Exception:
            pass
    webbrowser.open(url)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="VertexBridge — Vertex AI 转 OpenAI 兼容 API 代理（含 Web GUI）"
    )
    parser.add_argument("--lan", action="store_true", help="开启局域网多端共享")
    parser.add_argument("--port", type=int, help="覆盖监听端口，默认 8787")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args()

    state = AppState(_BASE_DIR)

    overrides: Dict[str, Any] = {}
    if args.lan:
        overrides["listen_scope"] = "lan"
    if args.port:
        overrides["port"] = args.port
    if overrides:
        state.update_config(overrides)

    cfg = state.get_config()
    port = int(cfg.get("port", 8787))
    gui_url = f"http://localhost:{port}"

    # If already running, just open the GUI window and exit cleanly
    try:
        with urllib.request.urlopen(f"{gui_url}/api/status", timeout=0.8) as r:
            if r.status == 200:
                if not args.no_browser:
                    _open_browser(gui_url)
                return
    except Exception:
        pass

    server = create_server(state)

    if not args.no_browser:
        threading.Timer(0.4, lambda: _open_browser(gui_url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
