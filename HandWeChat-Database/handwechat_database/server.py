"""HTTP 服务：路由、鉴权与 JSON 编解码。"""
from __future__ import annotations

import json
import logging
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .service import DatabaseService

log = logging.getLogger("handwechat_database.http")

MAX_BODY_BYTES = 1024 * 1024
# 超过该耗时的请求打 WARNING，便于定位客户端「urlopen error timed out」的根因。
SLOW_REQUEST_SECONDS = 0.5


class DatabaseHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    # Windows 下 SO_REUSEADDR 允许两个进程绑定同一端口，关闭以保证单实例。
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, addr, service: DatabaseService):
        self.service = service
        super().__init__(addr, ApiHandler)

    def handle_error(self, request, client_address):
        """客户端主动断开 keep-alive 连接时不打印 traceback。"""
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError,
                            BrokenPipeError)):
            log.debug("client disconnected: %s (%s)", client_address, exc)
            return
        super().handle_error(request, client_address)


class ApiHandler(BaseHTTPRequestHandler):
    server_version = "HandWeChatDatabase/0.1"
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")

    def _handle(self, method: str) -> None:
        started = time.monotonic()
        try:
            self._dispatch_request(method)
        finally:
            elapsed = time.monotonic() - started
            if elapsed >= SLOW_REQUEST_SECONDS:
                log.warning(
                    "slow request: %s %s %.0fms",
                    method, self.path, elapsed * 1000.0,
                )

    def _dispatch_request(self, method: str) -> None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._send(400, {"error": "invalid Content-Length",
                             "code": "bad_request"})
            return
        if length < 0 or length > MAX_BODY_BYTES:
            self._send(413, {"error": "request body too large",
                             "code": "payload_too_large"})
            return
        raw = self.rfile.read(length) if length else b""
        body = None
        if raw:
            try:
                body = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send(400, {"error": "invalid JSON body",
                                 "code": "bad_request"})
                return
            if not isinstance(body, dict):
                self._send(400, {"error": "JSON body must be an object",
                                 "code": "bad_request"})
                return
        try:
            status, data = self.server.service.handle_request(
                method, self.path, body, self._bearer_token())
        except Exception:
            log.exception("request failed: %s %s", method, self.path)
            status, data = 500, {"error": "internal error",
                                 "code": "internal_error"}
        self._send(status, data)

    def _bearer_token(self) -> str | None:
        header = self.headers.get("Authorization") or ""
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            return None
        return token.strip()

    def _send(self, status: int, data) -> None:
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, fmt, *args):
        log.debug("%s - %s", self.address_string(), fmt % args)


def build_server(host: str, port: int, service: DatabaseService) -> DatabaseHTTPServer:
    return DatabaseHTTPServer((host, port), service)
