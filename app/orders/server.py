# -*- coding: utf-8 -*-
"""自助下单系统（完全独立服务，默认监听 0.0.0.0:8888）。

与查课系统完全分离：自己的 HTTP 监听/生命周期/页面/接口/审核后台，不注册到查课 http_server。
学员端：/ ；独立审核后台：/review（使用后台管理员账号登录，独立 Cookie cx_ord_sid）。
"""
from __future__ import annotations

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ..core import db
from ..core.bus import emit_log
from ..server import auth
from . import service

STATIC_DIR = Path(__file__).parent / "static"
_host = "0.0.0.0"
_port = 8888
_httpd: ThreadingHTTPServer | None = None

_rate_lock = threading.Lock()
_rate_hits: dict[tuple[str, str], list[float]] = {}


def _rate_allow(ip: str, bucket: str, limit: int, window: float) -> tuple[bool, int]:
    now = time.time()
    key = (str(ip or ""), str(bucket or ""))
    with _rate_lock:
        hits = [t for t in _rate_hits.get(key, []) if now - t < window]
        if len(hits) >= int(limit):
            retry = max(1, int(window - (now - hits[0])) + 1)
            _rate_hits[key] = hits
            return False, retry
        hits.append(now)
        _rate_hits[key] = hits
        # 无界增长防护：活跃 IP 很少，定期淘汰过期桶即可。
        if len(_rate_hits) > 5000:
            cutoff = now - 86400.0
            for k in [k for k, v in _rate_hits.items() if not v or v[-1] < cutoff]:
                _rate_hits.pop(k, None)
        return True, 0


class OrderHandler(BaseHTTPRequestHandler):
    server_version = "CxStudy-Order"

    def log_message(self, fmt, *args):
        try:
            # 票据走查询串：日志必须脱敏，否则日志可被用来冒用下单会话。
            line = re.sub(r"(ticket=)[^&\s\"']+", r"\1***", fmt % args)
            print(f"[order] {self.address_string()} {line}")
        except Exception:  # noqa: BLE001
            pass

    def _json(self, obj, code: int = 200, headers=None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (headers or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(body)

    def _html(self, body: bytes, code: int = 200):
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
                         "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(body)

    def _cookie(self, name: str) -> str:
        raw = self.headers.get("Cookie", "") or ""
        for part in raw.split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
        return ""

    def _body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0:
                return {}
            if n > 1_000_000:
                return {}
            data = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            return data if isinstance(data, dict) else {}
        except (ValueError, UnicodeDecodeError):
            return {}

    def _review_user(self) -> dict | None:
        return auth.session(self._cookie("cx_ord_sid"))

    def _guard(self, bucket: str, limit: int, window: float) -> bool:
        ip = self.client_address[0] if self.client_address else ""
        ok, retry = _rate_allow(ip, bucket, limit, window)
        if ok:
            return True
        self._json({"ok": False, "error": "rate_limited", "message": f"操作过于频繁，请 {retry} 秒后再试", "retry_after": retry},
                   429, {"Retry-After": str(retry)})
        return False

    # ---------------------------------------------------------- GET
    def do_GET(self):  # noqa: N802
        u = urlparse(self.path)
        ip = self.client_address[0] if self.client_address else ""
        if u.path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if u.path in ("/", "/index.html"):
            return self._html((STATIC_DIR / "index.html").read_bytes())
        if u.path in ("/review", "/review/"):
            return self._html((STATIC_DIR / "review.html").read_bytes())
        if u.path == "/api/order/status":
            q = parse_qs(u.query)
            return self._json(service.ticket_orders((q.get("ticket") or [""])[0]))
        if u.path == "/api/review/me":
            cur = self._review_user()
            return self._json({"ok": True, "user": cur})
        if u.path == "/api/review/orders":
            if not self._guard("review_list", 120, 600):
                return
            cur = self._review_user()
            if not cur:
                return self._json({"ok": False, "error": "login_required", "message": "please login"}, 401)
            if cur.get("must_change"):
                return self._json({"ok": False, "error": "must_change_password", "message": "must_change"}, 403)
            q = parse_qs(u.query)
            res = service.admin_list((q.get("status") or [""])[0])
            return self._json(res)
        return self._json({"error": "not_found", "message": "自助下单系统只提供 / 下单页、/review 审核后台及对应接口"}, 404)

    # ---------------------------------------------------------- POST
    def do_POST(self):  # noqa: N802
        u = urlparse(self.path)
        ip = self.client_address[0] if self.client_address else ""
        body = self._body()
        if u.path == "/api/order/login":
            if not self._guard("login", 20, 600):
                return
            res = service.login_and_list(str(body.get("phone") or ""), str(body.get("password") or ""), ip)
            return self._json(res, 200 if res.get("ok") else 400)
        if u.path == "/api/order/submit":
            if not self._guard("submit", 30, 600):
                return
            res = service.submit_order(str(body.get("ticket") or ""), body.get("course_refs"), str(body.get("note") or ""), ip)
            if res.get("ok"):
                code = 200
            elif res.get("error") == "ticket_expired":
                code = 401
            elif res.get("error") in ("pending_exists", "forbidden_course"):
                code = 409
            else:
                code = 400
            return self._json(res, code)
        if u.path == "/api/review/login":
            if not self._guard("review_login", 20, 600):
                return
            uname = str(body.get("username") or "").strip()
            res = auth.login(uname, str(body.get("password") or ""), ip=ip, ua=self.headers.get("User-Agent", ""))
            if not res.get("ok"):
                self._json({"ok": False, "error": res.get("error") or "login_failed", "message": str(res.get("message") or "账号或密码错误")}, 401)
                return
            token = res.get("token") or ""
            out = {"ok": True, "user": res.get("user") or {}}
            self._json(out, 200, {"Set-Cookie": f"cx_ord_sid={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200"})
            return
        if u.path == "/api/review/logout":
            auth.logout(self._cookie("cx_ord_sid"))
            return self._json({"ok": True}, 200, {"Set-Cookie": "cx_ord_sid=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"})
        if u.path in ("/api/review/orders/approve", "/api/review/orders/reject"):
            if not self._guard("review_action", 60, 600):
                return
            cur = self._review_user()
            if not cur:
                return self._json({"ok": False, "error": "login_required", "message": "please login"}, 401)
            if cur.get("must_change"):
                return self._json({"ok": False, "error": "must_change_password", "message": "首次登录需先修改初始密码"}, 403)
            if cur.get("role") != "admin":
                return self._json({"ok": False, "error": "forbidden", "message": "admin only"}, 403)
            actor = str(cur.get("username") or "admin")
            try:
                oid = int(body.get("order_id") or 0)
            except (TypeError, ValueError):
                oid = 0
            if u.path.endswith("/approve"):
                res = service.approve_order(oid, actor, ip)
            else:
                res = service.reject_order(oid, actor, str(body.get("remark") or ""), ip)
            if res.get("ok"):
                return self._json(res)
            code = 404 if res.get("error") == "order_not_found" else (409 if res.get("error") in ("processing", "bad_status", "desktop_not_running") else 400)
            return self._json(res, code)
        return self._json({"error": "not_found", "message": "自助下单系统不提供该接口"}, 404)


def start(host: str = "0.0.0.0", port: int = 8888) -> ThreadingHTTPServer:
    global _httpd, _port, _host
    if _httpd is not None:
        stop()
    srv = ThreadingHTTPServer((str(host or "0.0.0.0"), int(port)), OrderHandler)
    _httpd = srv
    _host = str(host or "0.0.0.0")
    _port = int(srv.server_address[1])
    threading.Thread(target=srv.serve_forever, daemon=True, name="order-server").start()
    try:
        emit_log("INFO", "order", f"自助下单系统已启动：http://{_host}:{_port}/ （独立服务；审核后台 /review）")
    except Exception:  # noqa: BLE001
        pass
    return srv


def stop() -> None:
    global _httpd
    srv = _httpd
    _httpd = None
    if srv is not None:
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:  # noqa: BLE001
            pass


def is_running() -> bool:
    return _httpd is not None


def get_port() -> int:
    return int(_port) if _httpd is not None else 0


def get_host() -> str:
    return _host
