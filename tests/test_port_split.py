# -*- coding: utf-8 -*-
"""查课 / 后台分端口：查课端口公开（无 token、记录 IP），后台端口只提供 /admin 管理后台。"""

from __future__ import annotations

import http.client
import http.cookiejar
import http.cookies as http_cookies
import json
import os
import urllib.error
import urllib.parse
import urllib.request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.core import db  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo  # noqa: E402
from app.server import auth  # noqa: E402

ADMIN_PW = "Admin12345"


def _fresh(tmp_path, name="split.db"):
    db.close_current()
    db.init_db(tmp_path / name)
    return auth.ensure_schema()


def _opener():
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def _call(opener, method, url, token=None, body=None, raw=False, follow=True):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token is not None:
        headers["X-Token"] = token
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    op = opener or urllib.request.build_opener()
    with op.open(req, timeout=10) as r:
        payload = r.read()
        if raw:
            return r.status, payload, dict(r.headers), r.geturl()
        return (json.loads(payload.decode("utf-8")) if payload else None)


def _status(opener, method, url, token=None, body=None):
    try:
        _call(opener, method, url, token=token, body=body, raw=True)
        return 200
    except urllib.error.HTTPError as exc:
        return exc.code


def _enable_admin(initial):
    assert auth.change_own_password(1, initial, ADMIN_PW)["ok"]


# ---------------------------------------------------------------- 端口分离 / 查课无口令 / 后台隔离
def test_split_ports_student_open_admin_isolated(tmp_path, monkeypatch):
    from app.server import http_server  # noqa: PLC0415

    initial = _fresh(tmp_path, "split_iso.db")
    _enable_admin(initial)
    AccountRepo.upsert(uid="uidS1", phone="13800001001", extra={"name": "张三", "uname": "2025100101"})
    calls = []
    monkeypatch.setattr(http_server, "_refresh", lambda aid: calls.append(aid) or {"ok": True, "updated": 0, "errors": 0})
    http_server._refresh_last.clear()
    try:
        httpd = http_server.start("127.0.0.1", 0, token="AdmTok", admin_port=0)
        sport, aport = http_server.get_port(), http_server.get_admin_port()
        assert sport == httpd.server_address[1]
        assert sport != aport and http_server.is_split() is True
        sbase, abase = f"http://127.0.0.1:{sport}", f"http://127.0.0.1:{aport}"

        # ---- 查课端口：匿名（无任何 token / Cookie）即可查询、看页面、取二维码 ----
        anon = urllib.request.build_opener()
        st, body, _, _ = _call(anon, "GET", sbase + "/", raw=True)
        assert st == 200 and "查课程进度" in body.decode("utf-8", "replace")
        res = _call(anon, "GET", sbase + "/api/lookup?account=2025100101")
        assert res["found"] is True and res["name"] == "张*" and res["scope"]
        assert "percent" in _call(anon, "GET", sbase + "/api/summary")
        st, png, headers, _ = _call(anon, "GET", sbase + "/api/qr.png", raw=True)
        assert st == 200 and png[:4] == bytes([0x89]) + b"PNG"
        assert headers.get("Content-Type", "").startswith("image/png")
        # 带错误 token 也不影响查课端口（token 对它完全无效）
        assert "percent" in _call(anon, "GET", sbase + "/api/summary?token=WRONG")
        # 带 scope 的回源刷新照常工作
        r = _call(anon, "POST", sbase + f"/api/refresh?account_id={res['account_id']}&scope={res['scope']}")
        assert r["ok"] is True and calls == [res["account_id"]]

        # ---- 查课端口不暴露任何后台路由 ----
        for path in ("/admin", "/api/admin/me", "/api/admin/overview", "/api/admin/users"):
            assert _status(anon, "GET", sbase + path) == 404, path
        assert _status(anon, "POST", sbase + "/api/admin/login", body={"username": "admin", "password": ADMIN_PW}) == 404
        assert _status(anon, "POST", sbase + "/api/rebuild?course_ref=1", body={}) == 404

        # ---- 后台端口：只提供 /admin 与 /api/admin/*（仍要口令 + 账号登录） ----
        raw = http.client.HTTPConnection("127.0.0.1", aport, timeout=5)
        raw.request("GET", "/")
        rr = raw.getresponse()
        assert rr.status == 302 and rr.getheader("Location") == "/admin"
        rr.read(); raw.close()

        anon = urllib.request.build_opener()
        assert _status(anon, "GET", abase + "/admin") == 401
        assert _status(anon, "GET", abase + "/api/admin/me") == 401
        assert _status(anon, "POST", abase + "/api/admin/login", body={"username": "admin", "password": ADMIN_PW}) == 401
        assert _call(anon, "GET", abase + "/api/admin/me?token=AdmTok")["user"] is None   # 口令门槛通过，但未登录账号
        # 学员端接口不会出现在后台端口
        assert _status(anon, "GET", abase + "/api/lookup?account=2025100101&token=AdmTok") == 404
        assert _status(anon, "GET", abase + "/api/summary?token=AdmTok") == 404
        assert _status(anon, "GET", abase + "/api/qr.png?token=AdmTok") == 404

        # 后台页面：首次带 token 换取 HttpOnly Cookie 后落在干净地址；之后同浏览器可免 token 调后台 API
        jar = _opener()
        resp = jar.open(abase + "/admin?token=AdmTok", timeout=5)
        page = resp.read().decode("utf-8", "replace")
        assert resp.status == 200 and resp.geturl() == abase + "/admin" and "loginView" in page
        assert _call(jar, "GET", abase + "/api/admin/me")["user"] is None      # 口令门槛已过，但尚未登录账号

        # 后台登录 + overview 报告双端口
        login = _call(jar, "POST", abase + "/api/admin/login", body={"username": "admin", "password": ADMIN_PW})
        assert login["ok"] is True
        ov = _call(jar, "GET", abase + "/api/admin/overview")
        assert ov["split_ports"] is True and ov["port"] == sport and ov["admin_port"] == aport
        # 后台改端口：两个端口相同 → 拒绝且不重启
        bad = _call(jar, "POST", abase + "/api/admin/port", body={"port": 19001, "admin_port": 19001})
        assert bad["ok"] is False and bad["error"] == "bad_admin_port"
    finally:
        http_server._refresh_last.clear()
        http_server.stop_current()
        db.close_current()


# ---------------------------------------------------------------- 查课端口记录 IP
def test_portal_visits_recorded_and_visible_to_admin(tmp_path):
    from app.server import http_server  # noqa: PLC0415

    initial = _fresh(tmp_path, "visits.db")
    _enable_admin(initial)
    AccountRepo.upsert(uid="uidV1", phone="13800002001", extra={"name": "甲", "uname": "2025200201"})
    AccountRepo.upsert(uid="uidV2", phone="13800002002", extra={"name": "乙", "uname": "2025200202"})
    http_server._visit_seen.clear()
    httpd = http_server.start("127.0.0.1", 0, token="T", admin_port=0)
    sport, aport = http_server.get_port(), http_server.get_admin_port()
    sbase, abase = f"http://127.0.0.1:{sport}", f"http://127.0.0.1:{aport}"
    try:
        anon = urllib.request.build_opener()
        _call(anon, "GET", sbase + "/", raw=True)
        _call(anon, "GET", sbase + "/api/lookup?account=2025200201")
        _call(anon, "GET", sbase + "/api/lookup?account=2025200201")     # 60 秒内重复 → 合并，不新增
        _call(anon, "GET", sbase + "/api/lookup?account=2025200202")     # 不同学号 → 新记录
        _call(anon, "GET", sbase + "/api/lookup?account=nobody-xyz")
        rows = [dict(r) for r in db.query("SELECT ip, path, query_key, status, ua FROM portal_visit ORDER BY id")]
        assert len(rows) == 4, rows
        assert rows[0]["ip"] == "127.0.0.1" and rows[0]["path"] == "page" and rows[0]["status"] == 200
        lookups = [r for r in rows if r["path"] == "lookup"]
        assert [r["query_key"] for r in lookups] == ["2025200201", "2025200202", "nobody-xyz"]
        assert all(r["ip"] == "127.0.0.1" and r["status"] == 200 for r in lookups)
        # 留痕里没有任何口令 / scope / Cookie
        blob = json.dumps(rows, ensure_ascii=False)
        assert "T" not in [r["query_key"] for r in rows]
        assert "scope" not in blob and "token" not in blob and "cx_sid" not in blob
        # 轮询类接口不落库（只记录页面打开 / 学号查询 / 手动刷新）
        _call(anon, "GET", sbase + "/api/summary")
        _call(anon, "GET", sbase + "/api/running")
        assert db.query_one("SELECT COUNT(*) AS n FROM portal_visit")["n"] == 4

        # 后台：管理员带口令登录后能看访问记录、按 IP 筛选、概览有访客统计
        jar = _opener()
        jar.open(abase + "/admin?token=T", timeout=5).read()
        assert _call(jar, "POST", abase + "/api/admin/login", body={"username": "admin", "password": ADMIN_PW})["ok"]
        data = _call(jar, "GET", abase + "/api/admin/visits")
        assert data["distinct_ips"] == 1 and len(data["visits"]) == 4
        kinds = [v["kind"] for v in data["visits"]]
        assert "lookup" in kinds and "page" in kinds
        assert any(v["query_key"] == "2025200201" for v in data["visits"])
        only = _call(jar, "GET", abase + "/api/admin/visits?ip=127.0.0.1")
        assert len(only["visits"]) == 4
        none = _call(jar, "GET", abase + "/api/admin/visits?ip=10.9.9.9")
        assert none["visits"] == [] and none["distinct_ips"] == 1
        ov = _call(jar, "GET", abase + "/api/admin/overview")
        assert ov["visitor_ips"] == 1 and ov["visits_today"] == 4
    finally:
        http_server._visit_seen.clear()
        http_server.stop_current()
        db.close_current()


# ---------------------------------------------------------------- 非回环监听：后台强制口令，查课仍不要口令
def test_non_loopback_generates_admin_token_but_student_stays_open(tmp_path, monkeypatch):
    from app.server import http_server  # noqa: PLC0415

    _fresh(tmp_path, "split_lan.db")
    # 模拟「非回环监听」：服务仍绑定在本机回环地址上便于测试访问，但 start() 认为是对外监听
    monkeypatch.setattr(http_server, "_is_loopback", lambda h: False)
    try:
        http_server.start("127.0.0.1", 0, token="", admin_port=0)
        tok = http_server.get_token()
        assert len(tok) >= 20 and http_server.is_split()
        sport, aport = http_server.get_port(), http_server.get_admin_port()
        anon = urllib.request.build_opener()
        # 查课端口：自动生成的后台口令对它无效，匿名照样能查
        res = _call(anon, "GET", f"http://127.0.0.1:{sport}/api/lookup?account=nobody")
        assert res["found"] is False
        st, body, _, _ = _call(anon, "GET", f"http://127.0.0.1:{sport}/", raw=True)
        assert st == 200 and "查询" in body.decode("utf-8", "replace")
        # 后台端口：没带自动生成的口令一律 401；带上即可通过门槛（仍需账号登录）
        assert _status(anon, "GET", f"http://127.0.0.1:{aport}/admin") == 401
        assert _status(anon, "GET", f"http://127.0.0.1:{aport}/api/admin/me") == 401
        me = _call(anon, "GET", f"http://127.0.0.1:{aport}/api/admin/me?token={tok}")
        assert me["user"] is None
    finally:
        http_server.stop_current()
        db.close_current()
