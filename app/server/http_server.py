# -*- coding: utf-8 -*-
"""内网查课系统：把课程进度做成 Web 看板，内网任意设备打开即查。

- 不吐 cookie / 密码：只回课程进度等展示数据；
- 「刷新进度」逐课拉服务端进度（chaoxing）并落库，进度权威口径是服务端任务点数；
- 可选访问口令（``--token``）：内网也不全可信，口令不为空时 ``?token=`` 或 ``X-Token``
  头必须匹配。

用法::

    python -m app.server --port 8600 --token abc123
    # 或在桌面端打包 exe 同级：python -m app.server --db data/cxstudy.db
"""
from __future__ import annotations

import argparse
import hmac
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ..core.repo import AccountRepo, ConfigRepo, CourseRepo
from ..engines.account import account_manager
from . import auth

STATIC_DIR = Path(__file__).parent
_token = ""
_refresh_lock = threading.Lock()
# 重刷：course_ref -> 开始时间戳。web 模式不导入 Qt，所以不用 scheduler 的
# QThreadPool，直接裸线程跑 StudyEngine（API 模式，不需要浏览器）。
_running: dict[int, float] = {}
_running_lock = threading.Lock()
# 当前服务实例与监听参数（网页端改端口时要先停旧的再起新的）。
_httpd: ThreadingHTTPServer | None = None
_host = "0.0.0.0"
_port = 8600
_bootstrap_password = ""


def _admin_enabled() -> bool:
    """网页后台（/admin）总开关：默认开，桌面端可一键关闭。"""
    try:
        return ConfigRepo.get("web.admin_enabled", "1") != "0"
    except Exception:  # noqa: BLE001
        return True


def _account_public(a: dict) -> dict:
    """后台展示用的账号信息（绝不含 cookie / 密码密文）。"""
    extra = a.get("extra") or {}
    return {
        "id": a["id"],
        "name": extra.get("name") or a.get("remark") or str(a.get("uid")),
        "uname": extra.get("uname") or "",
        "uid": a.get("uid"),
        "state": a.get("state"),
        "login": extra.get("login"),
    }


def _courses_payload(account_id: int) -> list[dict]:
    out = []
    for c in CourseRepo.list_for_account(account_id):
        out.append({
            "id": c["id"],
            "name": c.get("name"),
            "progress": c.get("progress"),
            "done": c.get("done_points") or 0,
            "total": c.get("total_points") or 0,
            "status": c.get("status"),
            "course_id": c.get("course_id"),
            "clazz_id": c.get("clazz_id"),
        })
    return out


def _filtered_courses(account_id: int) -> list[dict]:
    """返回该账号的**全部课程**（与桌面端「运行监控」看到的课程一致）。

    早期只放「正在刷/已完成」的课，学员查课时看不到自己的其他课，以为系统漏课；
    现在全量返回，仅额外标注哪门正在重刷，前端按状态上色。
    """
    with _running_lock:
        brushing = set(_running.keys())
    out = []
    for c in CourseRepo.list_for_account(account_id):
        done = int(c.get("done_points") or 0)
        total = int(c.get("total_points") or 0)
        is_brushing = c["id"] in brushing
        if is_brushing:
            status = "brushing"
        elif (c.get("status") == "finished") or (total > 0 and done >= total):
            status = "finished"
        elif done > 0:
            status = "running"
        else:
            status = "not_started"
        out.append({
            "id": c["id"],
            "name": c.get("name"),
            "progress": c.get("progress"),
            "done": done,
            "total": total,
            "status": status,
        })
    return out


def _lookup(account: str) -> dict:
    """按 学号 / 手机号 / uid 查单个账号，只回该账号过滤后的课程。"""
    key = (account or "").strip()
    if not key:
        return {"found": False, "error": "empty"}
    for a in AccountRepo.list_all():
        extra = a.get("extra") or {}
        ids = {str(a.get("uid") or ""), str(extra.get("uname") or ""),
               str(extra.get("phone") or "")}
        ids.discard("")
        if key in ids:
            return {
                "found": True,
                "name": extra.get("name") or a.get("remark") or str(a.get("uid")),
                "uname": extra.get("uname") or "",
                "uid": a.get("uid"),
                "courses": _filtered_courses(a["id"]),
            }
    return {"found": False, "error": "not_found"}


def _chapters_payload(course_ref: int) -> list[dict]:
    """章节级进度：复用 progress.chapter_progress（按章聚合任务点完成数）。"""
    from ..engines.progress import chapter_progress  # noqa: PLC0415

    return [
        {
            "chapter_ref": c.get("chapter_ref"),
            "name": c.get("chapter_name"),
            "done": c.get("done", 0),
            "total": c.get("total", 0),
            "percent": c.get("percent", 0),
        }
        for c in chapter_progress(course_ref)
    ]


def _running_payload() -> list[dict]:
    with _running_lock:
        now = time.time()
        return [{"course_ref": k, "elapsed": round(now - v, 1)}
                for k, v in _running.items()]


def _rebuild(course_ref: int) -> dict:
    """网页端「重刷」：起线程跑 StudyEngine.run_course（API 模式）。

    - 同一课程已在刷则拒绝（防狂点）；
    - 只回「已启动」，不等它跑完（刷课动辄几分钟，HTTP 不能挂住）；
    - 进度由 StudyEngine 自己落库，前端轮询 /api/courses 看结果。
    """
    course = CourseRepo.get(course_ref)
    if not course:
        return {"ok": False, "error": "course_not_found"}
    account_id = int(course.get("account_id") or 0)
    with _running_lock:
        if course_ref in _running:
            return {"ok": False, "error": "already_running"}
        _running[course_ref] = time.time()

    def _work() -> None:
        session = account_manager.worker_session(account_id)
        try:
            if session is None:
                return
            from ..engines.study import StudyEngine  # noqa: PLC0415

            engine = StudyEngine(session)
            try:
                engine.run_course(course_ref)
            finally:
                engine.close()
        except Exception:
            pass
        finally:
            if session is not None:
                session.close()
            with _running_lock:
                _running.pop(course_ref, None)

    threading.Thread(target=_work, daemon=True,
                     name=f"rebuild-{course_ref}").start()
    return {"ok": True, "started": True, "course_ref": course_ref}


def _summary() -> dict:
    from ..engines.progress import global_progress  # noqa: PLC0415

    g = global_progress()
    return {
        "courses": g.get("courses", 0),
        "done": g.get("done", 0),
        "total": g.get("total", 0),
        "percent": g.get("percent", 0),
    }


def _refresh(account_id: int) -> dict:
    """逐课拉服务端进度并落库；进度权威口径是服务端任务点数。"""
    session = account_manager.worker_session(account_id)
    if not session:
        return {"ok": False, "error": "no_session"}
    courses = CourseRepo.list_for_account(account_id)
    updated = errors = 0
    try:
        with _refresh_lock:
            for c in courses:
                try:
                    sp = session.api.get_server_progress(c["course_id"], c["clazz_id"])
                    if sp.get("ok"):
                        CourseRepo.set_counts(
                            c["id"], int(sp["total"]), int(sp["done"]))
                        updated += 1
                    else:
                        errors += 1
                except Exception:
                    errors += 1
    finally:
        session.close()
    return {"ok": True, "updated": updated, "errors": errors,
            "courses": _courses_payload(account_id)}


class Handler(BaseHTTPRequestHandler):
    server_version = "CxStudy-Web"

    def log_message(self, fmt, *args):  # 安静：不把请求刷到 stderr
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _html(self, body: bytes, code=200):
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _auth(self) -> bool:
        if not _token:
            return True
        q = parse_qs(urlparse(self.path).query)
        got = (q.get("token") or [self.headers.get("X-Token", "")])[0]
        return hmac.compare_digest(got.encode("utf-8"), _token.encode("utf-8"))

    # ---------------------------------------------------------- 后台会话
    def _cookie(self, name: str) -> str:
        raw = self.headers.get("Cookie", "") or ""
        for part in raw.split(";"):
            key, _, val = part.strip().partition("=")
            if key == name:
                return val
        return ""

    def _user(self) -> dict | None:
        return auth.session(self._cookie("cx_sid"))

    def _body_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            if length > 1_000_000:
                raise ValueError("request body too large")
            return json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return {}

    def _json_cookie(self, obj, token: str = "", code: int = 200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if token:
            self.send_header(
                "Set-Cookie",
                f"cx_sid={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200")
        self.end_headers()
        self.wfile.write(body)

    def _require_user(self, *, admin: bool = False, perm: str | None = None):
        cur = self._user()
        if not cur:
            self._json({"error": "login_required"}, 401)
            return None
        if admin and cur.get("role") != "admin":
            self._json({"error": "forbidden"}, 403)
            return None
        if perm and not auth.check_perm(cur, perm):
            self._json({"error": "forbidden"}, 403)
            return None
        return cur

    def _admin_get(self, u):
        path = u.path
        if path == "/api/admin/me":
            cur = self._user()
            return self._json({"user": cur})
        cur = self._require_user()
        if cur is None:
            return
        if path == "/api/admin/users":
            if cur.get("role") != "admin":
                return self._json({"error": "forbidden"}, 403)
            return self._json({"users": auth.list_users()})
        if path == "/api/admin/accounts":
            if not auth.check_perm(cur, "view"):
                return self._json({"error": "forbidden"}, 403)
            return self._json([_account_public(a) for a in AccountRepo.list_all()])
        if path == "/api/admin/courses":
            if not auth.check_perm(cur, "view"):
                return self._json({"error": "forbidden"}, 403)
            q = parse_qs(u.query)
            aid = int((q.get("account_id") or ["0"])[0])
            return self._json(_courses_payload(aid))
        return self._json({"error": "not found"}, 404)

    def _admin_post(self, u):
        path = u.path
        if path == "/api/admin/login":
            body = self._body_json()
            res = auth.login(str(body.get("username") or ""),
                             str(body.get("password") or ""))
            if res.get("ok"):
                return self._json_cookie(res, token=res["token"])
            return self._json(res)
        if path == "/api/admin/logout":
            auth.logout(self._cookie("cx_sid"))
            return self._json_cookie({"ok": True})
        cur = self._require_user()
        if cur is None:
            return
        if path.startswith("/api/admin/users") and cur.get("role") != "admin":
            return self._json({"error": "forbidden"}, 403)
        body = self._body_json()
        if path == "/api/admin/users":
            return self._json(auth.create_user(
                str(body.get("username") or ""), str(body.get("password") or ""),
                role=str(body.get("role") or "user"), perms=body.get("perms")))
        if path == "/api/admin/users/update":
            return self._json(auth.update_user(
                int(body.get("id") or 0),
                password=body.get("password") or None,
                state=body.get("state") or None,
                perms=body.get("perms"),
                role=body.get("role") or None))
        if path == "/api/admin/users/delete":
            return self._json(auth.delete_user(int(body.get("id") or 0)))
        if path == "/api/admin/users/reset":
            return self._json(auth.reset_fails(int(body.get("id") or 0)))
        if path == "/api/admin/port":
            # 端口是管理员操作：学员页面不提供，且必须管理员会话才能改。
            if cur.get("role") != "admin":
                return self._json({"error": "forbidden"}, 403)
            try:
                new_port = int(body.get("port") or 0)
            except (TypeError, ValueError):
                new_port = 0
            return self._json(_change_port(new_port))
        return self._json({"error": "not found"}, 404)

    def do_GET(self):
        u = urlparse(self.path)
        # 后台（/admin 与 /api/admin/*）走登录会话，不要求查课口令。
        if u.path == "/admin" or u.path.startswith("/api/admin/"):
            if not _admin_enabled():
                return self._json({"error": "admin_disabled",
                                   "message": "网页后台已在桌面端关闭"}, 404)
        if u.path == "/admin":
            return self._html((STATIC_DIR / "admin.html").read_bytes())
        if u.path.startswith("/api/admin/"):
            return self._admin_get(u)
        if not self._auth():
            return self._json({"error": "unauthorized"}, 401)
        if u.path in ("/", "/index.html"):
            return self._html((STATIC_DIR / "index.html").read_bytes())
        if u.path == "/api/lookup":
            # 必须输入学号/账号才能查——不再提供「列出所有账号」的接口。
            q = parse_qs(u.query)
            return self._json(_lookup((q.get("account") or [""])[0]))
        if u.path == "/api/courses":
            q = parse_qs(u.query)
            aid = int((q.get("account_id") or ["0"])[0])
            return self._json(_courses_payload(aid))
        if u.path == "/api/chapters":
            q = parse_qs(u.query)
            cref = int((q.get("course_ref") or ["0"])[0])
            return self._json(_chapters_payload(cref))
        if u.path == "/api/running":
            return self._json(_running_payload())
        if u.path == "/api/summary":
            return self._json(_summary())
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        if u.path.startswith("/api/admin/"):
            return self._admin_post(u)
        if not self._auth():
            return self._json({"error": "unauthorized"}, 401)
        if u.path == "/api/refresh":
            q = parse_qs(u.query)
            aid = int((q.get("account_id") or ["0"])[0])
            return self._json(_refresh(aid))
        if u.path == "/api/rebuild":
            q = parse_qs(u.query)
            cref = int((q.get("course_ref") or ["0"])[0])
            return self._json(_rebuild(cref))
        return self._json({"error": "not found"}, 404)


def _change_port(new_port: int) -> dict:
    """网页端改端口：存配置 → 停旧服务 → 在新端口起新服务。

    响应先回，重启放到后台线程（否则当前请求会被自己 shutdown 打断）。
    """
    global _port
    if not (1024 <= new_port <= 65535):
        return {"ok": False, "error": "bad_port"}
    old = _httpd
    _port = new_port
    try:
        ConfigRepo.set("web.port", str(new_port))
    except Exception:
        pass

    def _do() -> None:
        time.sleep(0.6)
        try:
            if old is not None:
                old.shutdown()
                old.server_close()   # shutdown 只停循环，server_close 才释放监听端口
        except Exception:
            pass
        try:
            start(_host, new_port, _token)
        except Exception:
            pass

    threading.Thread(target=_do, daemon=True, name="web-port-restart").start()
    return {"ok": True, "port": new_port, "note": "服务将在新端口重启"}


def start(host: str = "0.0.0.0", port: int = 8600,
          token: str = "") -> ThreadingHTTPServer:
    global _token, _httpd, _host, _port, _bootstrap_password
    _token = token
    _host = host
    _port = port
    _bootstrap_password = auth.ensure_schema() or auth.take_bootstrap_password() or ""
    httpd = ThreadingHTTPServer((host, port), Handler)
    _httpd = httpd
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def get_bootstrap_password() -> str:
    global _bootstrap_password
    value = _bootstrap_password
    _bootstrap_password = ""
    return value


def is_running() -> bool:
    return _httpd is not None


def stop_current() -> None:
    global _httpd
    httpd = _httpd
    _httpd = None
    if httpd is not None:
        try:
            httpd.shutdown()
            httpd.server_close()
        except Exception:
            pass


def main() -> None:
    from ..core import db  # noqa: PLC0415

    from .. import paths  # noqa: PLC0415

    p = argparse.ArgumentParser(description="CxStudy 内网查课系统")
    p.add_argument("--host", default="0.0.0.0", help="监听地址（默认全网卡）")
    p.add_argument("--port", type=int, default=8600)
    p.add_argument("--token", default="", help="访问口令（不填则不限制）")
    p.add_argument("--db", default="", help="cxstudy.db 路径（默认 data/cxstudy.db）")
    args = p.parse_args()

    if args.db:
        db.init_db(args.db)
    else:
        paths.DATA_DIR.mkdir(parents=True, exist_ok=True)
        db.init_db(paths.DB_PATH)

    httpd = start(args.host, args.port, args.token)
    bootstrap = get_bootstrap_password()
    print(f"CxStudy 内网查课系统已启动：http://{args.host}:{args.port}/"
          + (f"  （口令：?token={args.token}）" if args.token else ""))
    if bootstrap:
        print(f"首次后台管理员：admin，初始密码：{bootstrap}（请登录后立即修改）")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        httpd.shutdown()
        httpd.server_close()


if __name__ == "__main__":
    main()
