# -*- coding: utf-8 -*-
"""查课页（学生进度面板）增强：数据新鲜度 / 未同步区分 / 手动刷新冷却 / 口令 Cookie 化 / 二维码 / 桌面端运行可见。"""

from __future__ import annotations

import http.client
import http.cookiejar
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.core import db  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo  # noqa: E402
from app.server import auth  # noqa: E402

ADMIN_PW = "Admin12345"


def _fresh(tmp_path, name="portal.db"):
    db.close_current()
    db.init_db(tmp_path / name)
    return auth.ensure_schema()


def _opener():
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def _call(opener, method, url, token=None, body=None, raw=False):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token is not None:
        headers["X-Token"] = token
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    with (opener or urllib.request.build_opener()).open(req, timeout=10) as r:
        payload = r.read()
        if raw:
            return r.status, payload, dict(r.headers)
        return (json.loads(payload.decode("utf-8")) if payload else None)


def _seed_courses():
    aid = AccountRepo.upsert(uid="uidP", phone="13800000100", extra={"name": "张三", "uname": "2025010100"})
    c_new = CourseRepo.upsert(aid, "cN", "clN", "未同步课程")            # 0/0 且没有任何本地任务
    c_run = CourseRepo.upsert(aid, "cR", "clR", "进行中课程")
    CourseRepo.set_counts(c_run, 10, 4, "running")
    c_done = CourseRepo.upsert(aid, "cD", "clD", "已完成课程")
    CourseRepo.set_counts(c_done, 5, 5, "finished")
    c_start = CourseRepo.upsert(aid, "cS", "clS", "未开始课程")
    CourseRepo.set_counts(c_start, 8, 0, "running")
    return aid, c_new, c_run, c_done, c_start


# ---------------------------------------------------------------- 新鲜度 / unsynced
def test_lookup_freshness_and_unsynced_status(tmp_path):
    from app.server import http_server  # noqa: PLC0415

    _fresh(tmp_path, "fresh.db")
    aid, c_new, c_run, c_done, c_start = _seed_courses()
    # set_counts 会刷新 synced_at：把进行中课程的时间戳压到两小时前，再写一次进度应被更新
    db.execute("UPDATE course SET synced_at=datetime('now','localtime','-2 hours') WHERE id=?", (c_run,))
    old = dict(db.query_one("SELECT synced_at FROM course WHERE id=?", (c_run,)))["synced_at"]
    CourseRepo.set_counts(c_run, 10, 5, "running")
    new = dict(db.query_one("SELECT synced_at FROM course WHERE id=?", (c_run,)))["synced_at"]
    assert new >= old and new != ""
    httpd = http_server.start("127.0.0.1", 0, token="T")
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        res = _call(None, "GET", base + "/api/lookup?account=2025010100", token="T")
        by = {c["name"]: c for c in res["courses"]}
        assert res.get("account_id") == aid and res.get("scope")
        # 四个状态互不混淆
        assert by["未同步课程"]["status"] == "unsynced"        # 0/0 无本地任务 → 未同步，而不是 0% 未开始
        assert by["进行中课程"]["status"] == "running" and by["进行中课程"]["done"] == 5
        assert by["已完成课程"]["status"] == "finished"
        assert by["未开始课程"]["status"] == "not_started"
        # 每门课都带 synced_at（学生页「数据更新于 x 分钟前」的来源）
        for c in res["courses"]:
            assert isinstance(c.get("synced_at"), str) and c["synced_at"]
        # 本地有任务但服务端汇总 0/0 的课不应再显示「未同步」
        from app.core.repo import TaskRepo  # noqa: PLC0415

        TaskRepo.upsert(by["未同步课程"]["id"], None, {"task_key": "tX", "task_type": "video", "title": "x"})
        res2 = _call(None, "GET", base + "/api/lookup?account=2025010100", token="T")
        again = {c["name"]: c for c in res2["courses"]}
        assert again["未同步课程"]["status"] == "not_started"
    finally:
        http_server.stop_current()
        db.close_current()


# ---------------------------------------------------------------- 手动刷新 + 按账号冷却
def test_refresh_rate_limited_per_account_and_scope(tmp_path, monkeypatch):
    from app.server import http_server  # noqa: PLC0415

    _fresh(tmp_path, "refresh.db")
    a1 = AccountRepo.upsert(uid="uid1", phone="1", extra={"name": "甲", "uname": "2025001"})
    a2 = AccountRepo.upsert(uid="uid2", phone="2", extra={"name": "乙", "uname": "2025002"})
    calls = []

    def fake_refresh(aid):
        calls.append(aid)
        return {"ok": True, "updated": 2, "errors": 0, "courses": []}

    monkeypatch.setattr(http_server, "_refresh", fake_refresh)
    http_server._refresh_last.clear()
    httpd = http_server.start("127.0.0.1", 0, token="T")
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        s1 = _call(None, "GET", base + "/api/lookup?account=2025001", token="T")["scope"]
        s2 = _call(None, "GET", base + "/api/lookup?account=2025002", token="T")["scope"]
        # 首次刷新成功
        r = _call(None, "POST", base + f"/api/refresh?account_id={a1}&scope={s1}", token="T")
        assert r["ok"] is True and r["updated"] == 2 and calls == [a1]
        # 同账号 60 秒内再次刷新 → 429 rate_limited，不再调用 _refresh
        try:
            _call(None, "POST", base + f"/api/refresh?account_id={a1}&scope={s1}", token="T")
            raise AssertionError("冷却期内应 429")
        except urllib.error.HTTPError as exc:
            assert exc.code == 429
            body = json.loads(exc.read().decode("utf-8"))
            assert body["error"] == "rate_limited" and body["remain"] > 0
        assert calls == [a1]
        # 另一个账号不受影响（按账号而不是全局冷却）
        r = _call(None, "POST", base + f"/api/refresh?account_id={a2}&scope={s2}", token="T")
        assert r["ok"] is True and calls == [a1, a2]
        # 用乙的 scope 刷甲的账号 → 403 且不触发刷新
        try:
            _call(None, "POST", base + f"/api/refresh?account_id={a1}&scope={s2}", token="T")
            raise AssertionError("越权刷新应 403")
        except urllib.error.HTTPError as exc:
            assert exc.code == 403
        # 冷却到期后可再次刷新
        http_server._refresh_last[a1] = time.time() - http_server.REFRESH_COOLDOWN - 1
        r = _call(None, "POST", base + f"/api/refresh?account_id={a1}&scope={s1}", token="T")
        assert r["ok"] is True and calls[-1] == a1 and len(calls) == 3
        # 真正没发起刷新（ok False，例如没有可用会话）不占用冷却
        a3 = AccountRepo.upsert(uid="uid3", phone="3", extra={"name": "丙", "uname": "2025003"})
        s3 = _call(None, "GET", base + "/api/lookup?account=2025003", token="T")["scope"]
        monkeypatch.setattr(http_server, "_refresh", lambda aid: {"ok": False, "error": "no_session"})
        r = _call(None, "POST", base + f"/api/refresh?account_id={a3}&scope={s3}", token="T")
        assert r["ok"] is False and a3 not in http_server._refresh_last
        r = _call(None, "POST", base + f"/api/refresh?account_id={a3}&scope={s3}", token="T")
        assert r.get("error") == "no_session"      # 没有被 429 拦
    finally:
        http_server._refresh_last.clear()
        http_server.stop_current()
        db.close_current()


# ---------------------------------------------------------------- 口令 Cookie 化
def test_token_exchanged_to_httponly_cookie_and_clean_redirect(tmp_path):
    from app.server import http_server  # noqa: PLC0415

    _fresh(tmp_path, "cookie.db")
    AccountRepo.upsert(uid="uidC", phone="13800000200", extra={"name": "王五", "uname": "2025020200"})
    httpd = http_server.start("127.0.0.1", 0, token="Tok-ABC-123")
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        # 原始响应：302 → Location 去掉 token；Set-Cookie 是 HttpOnly 的 cx_gate
        raw = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        raw.request("GET", "/?token=Tok-ABC-123&from=class")
        resp = raw.getresponse()
        assert resp.status == 302
        assert resp.getheader("Location") == "/?from=class"
        sc = resp.getheader("Set-Cookie") or ""
        assert "cx_gate=Tok-ABC-123" in sc and "HttpOnly" in sc and "SameSite=Lax" in sc
        raw.close()

        # 带 Cookie 的浏览器：访问带 token 地址后最终落在干净地址，后续接口不再需要 token
        jar = _opener()
        r = jar.open(base + "/?token=Tok-ABC-123", timeout=5)
        body = r.read().decode("utf-8", "replace")
        assert r.status == 200 and r.geturl() == base + "/" and "token=" not in r.geturl()
        assert "查课程进度" in body
        res = _call(jar, "GET", base + "/api/lookup?account=2025020200")
        assert res["found"] is True and res["name"] == "王*"
        assert "percent" in _call(jar, "GET", base + "/api/summary")   # Cookie 已通过口令门槛
        # 同一 Cookie 也能通过 /admin 的口令门槛（页面仍要账号登录）
        r2 = jar.open(base + "/admin?token=Tok-ABC-123", timeout=5)
        assert r2.geturl() == base + "/admin" and r2.status == 200
        # 没有 Cookie 的新客户端：页面 / 接口仍然 401
        anon = urllib.request.build_opener()
        for path in ("/", "/api/summary", "/api/lookup?account=2025020200"):
            try:
                anon.open(base + path, timeout=5)
                raise AssertionError("无凭证应 401: " + path)
            except urllib.error.HTTPError as exc:
                assert exc.code == 401
        # 错误 token 不会写 Cookie
        bad = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        bad.request("GET", "/?token=WRONG")
        rb = bad.getresponse()
        assert rb.status == 401 and not rb.getheader("Set-Cookie")
        bad.close()
    finally:
        http_server.stop_current()
        db.close_current()


# ---------------------------------------------------------------- 二维码
def test_qr_png_endpoint_requires_auth_and_valid_url(tmp_path):
    from app.server import http_server  # noqa: PLC0415

    _fresh(tmp_path, "qr.db")
    httpd = http_server.start("127.0.0.1", 0, token="QrTok")
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        status, data, headers = _call(None, "GET", base + "/api/qr.png", token="QrTok", raw=True)
        assert status == 200 and data[:8] == bytes([0x89]) + b"PNG" + bytes([13, 10, 26, 10]) and len(data) > 300
        assert headers.get("Content-Type", "").startswith("image/png")
        # 无凭证 401
        try:
            urllib.request.urlopen(base + "/api/qr.png", timeout=5)
            raise AssertionError("二维码接口应要求口令")
        except urllib.error.HTTPError as exc:
            assert exc.code == 401
        # 只接受 http(s) 地址
        try:
            _call(None, "GET", base + "/api/qr.png?url=" + urllib.parse.quote("javascript:alert(1)"), token="QrTok")
            raise AssertionError("非 http(s) 的 url 应 400")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
        status, data2, _ = _call(None, "GET", base + "/api/qr.png?url=" + urllib.parse.quote("https://example.com/a"), token="QrTok", raw=True)
        assert status == 200 and data2[:4] == bytes([0x89]) + b"PNG"
    finally:
        http_server.stop_current()
        db.close_current()


# ---------------------------------------------------------------- 桌面端刷课对学生/后台可见
def test_desktop_scheduler_running_visible_in_student_and_admin_running(tmp_path):
    from app.scheduler import scheduler as sched_mod  # noqa: PLC0415
    from app.server import http_server  # noqa: PLC0415
    from app.ui.tokens import PALETTES  # noqa: F401, PLC0415  (确保与桌面端同环境)

    initial = _fresh(tmp_path, "deskrun.db")
    assert auth.change_own_password(1, initial, ADMIN_PW)["ok"]
    aid = AccountRepo.upsert(uid="uidD", phone="13800000300", extra={"name": "赵六", "uname": "2025030300"})
    c1 = CourseRepo.upsert(aid, "c1", "cl1", "桌面端正在刷的课")
    CourseRepo.set_counts(c1, 30, 10, "running")
    c2 = CourseRepo.upsert(aid, "c2", "cl2", "网页端重刷的课")
    CourseRepo.set_counts(c2, 20, 5, "running")

    class DummyUnit:
        def __init__(self):
            self.course_ref = c1
            self.account_id = aid
            self.state = "running"
            self.stat = {"done": 7, "total": 30, "failed": 1, "skipped": 0}

        def elapsed_seconds(self, now):
            return 42.0

    class DummyScheduler:
        def __init__(self):
            self._lock = threading.RLock()
            self._running = {"k": DummyUnit()}

    sched_mod.set_live_scheduler(DummyScheduler())
    with http_server._running_lock:
        http_server._running[c2] = time.time() - 5
    httpd = http_server.start("127.0.0.1", 0, token="T")
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        # 学生端：lookup 里桌面端正在刷的课是 brushing，且标明来源 desktop
        res = _call(None, "GET", base + "/api/lookup?account=2025030300", token="T")
        scope = res["scope"]
        by = {c["name"]: c for c in res["courses"]}
        d = by["桌面端正在刷的课"]
        assert d["status"] == "brushing" and d["running_source"] == "desktop" and d["desktop_elapsed"] >= 42
        w = by["网页端重刷的课"]
        assert w["status"] == "brushing" and w["running_source"] == "web"
        # 学生端 /api/running 同时返回两类来源（之前只显示网页重刷，桌面端刷课学生完全看不到）
        run = _call(None, "GET", base + "/api/running?scope=" + scope, token="T")
        srcs = {r["course_ref"]: r["source"] for r in run}
        assert srcs == {c1: "desktop", c2: "web"}
        assert next(r for r in run if r["course_ref"] == c1)["elapsed"] >= 42
        # 后台运行状态接口：两类来源 + 桌面端已汇报的 done/total
        admin = _opener()
        assert _call(admin, "POST", base + "/api/admin/login", token="T",
                     body={"username": "admin", "password": ADMIN_PW})["ok"]
        arun = _call(admin, "GET", base + "/api/admin/running", token="T")
        ad = next(r for r in arun if r["course_ref"] == c1)
        assert ad["source"] == "desktop" and ad["done"] == 7 and ad["total"] == 30
        assert ad["account_name"] == "赵六" and ad["course_name"] == "桌面端正在刷的课"
        ov = _call(admin, "GET", base + "/api/admin/overview", token="T")
        assert ov["running"] == 2
    finally:
        sched_mod.set_live_scheduler(None)
        with http_server._running_lock:
            http_server._running.pop(c2, None)
        http_server.stop_current()
        db.close_current()
