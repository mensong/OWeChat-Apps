# -*- coding: utf-8 -*-
"""内置 Web 管理界面：提醒列表、新增、删除与 cron 生成器预览。"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .handler import (
    REGISTER_FAILED_REPLY,
    cron_interval_error,
    normalize_cron,
    register_reminder,
)
from .models import Reminder, strip_group_count
from .store import ReminderStore
from .time_parser import cron_min_interval, is_cron, make_cron

log = logging.getLogger("reminder.web")

WEB_SENDER = ""
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8200
PREVIEW_COUNT = 3


def reminder_payload(reminder: Reminder) -> dict:
    data = reminder.to_dict()
    data["next_dt"] = _next_fire(reminder)
    return data


def _next_fire(reminder: Reminder) -> str | None:
    try:
        if reminder.is_cron:
            base = reminder.last_fired_dt() or reminder.created_dt()
            return make_cron(reminder.trigger_time, base).get_next(
                datetime
            ).isoformat(timespec="seconds")
        trigger_dt = reminder.trigger_datetime()
        return trigger_dt.isoformat(timespec="seconds") if trigger_dt else None
    except Exception:
        return None


_INDEX_HTML = Path(__file__).with_name("web_ui.html").read_text(encoding="utf-8")


def _make_handler(web: "WebServer") -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            path = urlsplit(self.path).path
            if path in ("/", "/index.html"):
                self._send_html(_INDEX_HTML)
            elif path == "/api/reminders":
                reminders = [reminder_payload(r) for r in web.store.snapshot()]
                self._send_json(200, {"ok": True, "reminders": reminders})
            else:
                self._send_json(404, {"ok": False, "error": "接口不存在。"})

        def do_POST(self) -> None:
            path = urlsplit(self.path).path
            if path == "/api/reminders":
                self._create_reminder()
            elif path == "/api/cron/preview":
                self._preview_cron()
            else:
                self._send_json(404, {"ok": False, "error": "接口不存在。"})

        def do_DELETE(self) -> None:
            path = urlsplit(self.path).path
            prefix = "/api/reminders/"
            if not path.startswith(prefix):
                self._send_json(404, {"ok": False, "error": "接口不存在。"})
                return
            reminder_id = unquote(path[len(prefix):])
            if not reminder_id:
                self._send_json(400, {"ok": False, "error": "缺少提醒 id。"})
                return
            if web.store.get(reminder_id) is None:
                self._send_json(404, {"ok": False, "error": "提醒不存在。"})
                return
            web.store.remove(reminder_id)
            log.info("Web 删除提醒 reminder_id=%s", reminder_id)
            self._send_json(200, {"ok": True})

        def _create_reminder(self) -> None:
            payload = self._read_json()
            if payload is None:
                self._send_json(400, {"ok": False, "error": "请求体不是合法 JSON。"})
                return
            trigger = str(payload.get("trigger") or "").strip()
            message = str(payload.get("message") or "").strip()
            chat_title = strip_group_count(
                str(payload.get("chat_title") or "").strip()
            )
            if not chat_title:
                self._send_json(400, {"ok": False, "error": "请填写会话名。"})
                return
            dispatch_id = f"web-{uuid.uuid4().hex[:12]}"
            try:
                reminder, reply = register_reminder(
                    web.store,
                    trigger,
                    WEB_SENDER,
                    message,
                    dispatch_id,
                    chat_title=chat_title,
                    min_cron_interval_minutes=web.min_cron_interval_minutes,
                )
            except Exception:
                log.exception("Web 登记提醒失败 trigger=%s", trigger)
                self._send_json(500, {"ok": False, "error": REGISTER_FAILED_REPLY})
                return
            if reminder is None:
                log.info("Web 提醒未登记 trigger=%s reply=%s", trigger, reply)
                self._send_json(400, {"ok": False, "error": reply})
                return
            log.info(
                "Web 登记提醒 trigger=%s chat=%s reminder_id=%s is_cron=%s",
                reminder.trigger_time,
                chat_title,
                reminder.id,
                reminder.is_cron,
            )
            self._send_json(
                201,
                {"ok": True, "reply": reply, "reminder": reminder_payload(reminder)},
            )

        def _preview_cron(self) -> None:
            payload = self._read_json()
            if payload is None:
                self._send_json(400, {"ok": False, "error": "请求体不是合法 JSON。"})
                return
            expr = str(payload.get("expr") or "").strip()
            if not expr:
                self._send_json(400, {"ok": False, "error": "请填写 cron 表达式。"})
                return

            canonical = normalize_cron(expr)
            if not is_cron(canonical):
                self._send_json(
                    400, {"ok": False, "error": "cron 表达式格式不正确，字段用 . 分隔。"}
                )
                return
            error = cron_interval_error(canonical, web.min_cron_interval_minutes)
            if error is not None:
                self._send_json(400, {"ok": False, "error": error})
                return
            try:
                cron = make_cron(canonical, datetime.now())
                nexts = [
                    cron.get_next(datetime).isoformat(timespec="seconds")
                    for _ in range(PREVIEW_COUNT)
                ]
                minutes = cron_min_interval(canonical).total_seconds() / 60
            except Exception:
                log.exception("Web cron 预览失败 expr=%s", canonical)
                self._send_json(
                    400, {"ok": False, "error": "cron 表达式无法计算触发时间。"}
                )
                return
            self._send_json(
                200,
                {
                    "ok": True,
                    "expr": expr,
                    "canonical": canonical,
                    "min_interval_minutes": round(minutes, 2),
                    "next": nexts,
                },
            )

        def _read_json(self) -> dict | None:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return None
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                return None
            return payload if isinstance(payload, dict) else None

        def _send_json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, html: str) -> None:
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            log.debug("web %s %s", self.address_string(), format % args)

    return Handler


class WebServer:
    def __init__(
        self,
        store: ReminderStore,
        *,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        min_cron_interval_minutes: int = 15,
    ) -> None:
        self.store = store
        self.host = host
        self.port = int(port)
        self.min_cron_interval_minutes = max(0, int(min_cron_interval_minutes))
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._httpd is not None:
            return
        httpd = ThreadingHTTPServer((self.host, self.port), _make_handler(self))
        httpd.daemon_threads = True
        self.port = int(httpd.server_address[1])
        self._httpd = httpd
        self._thread = threading.Thread(
            target=httpd.serve_forever, name="reminder-web", daemon=True
        )
        self._thread.start()
        log.info("Web 管理界面已启动 http://%s:%s", self.host, self.port)

    def stop(self) -> None:
        httpd = self._httpd
        self._httpd = None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        thread = self._thread
        self._thread = None
        if thread is not None:
            thread.join(timeout=3)
