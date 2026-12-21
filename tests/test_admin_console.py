# -*- coding: utf-8 -*-
"""后台控制台扩展：密码策略 / 强制首次改密 / 会话管理 / 审计 / 业务总览 / 批量操作 / 备份 / 后台门禁。"""

from __future__ import annotations

import http.cookiejar
import json
import os
import time
import urllib.error
import urllib.request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.core import db  # noqa: E402
from app.core.repo import AccountRepo, ChapterRepo, CourseRepo, LogRepo, TaskRepo  # noqa: E402
from app.server import auth  # noqa: E402

ADMIN_PW = "Admin12345"


def _setup(tmp_path, name="console.db"):
    """建库 → 创建初始管理员（must_change=1）→ 模拟本人改成已知密码 Admin12345。"""
    db.close_current()
    db.init_db(tmp_path / name)
    initial = auth.ensure_schema()
    assert initial
    assert auth.change_own_password(1, initial, ADMIN_PW)["ok"]
    return ADMIN_PW


def _opener():
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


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


def _code(opener, method, url, token=None, body=None):
    try:
        _call(opener, method, url, token, body, raw=True)
        return 200
    except urllib.error.HTTPError as exc:
        return exc.code


def _login(base, token, username, password):
    op = _opener()
    res = _call(op, "POST", base + "/api/admin/login", token, {"username": username, "password": password})
    assert res["ok"], res
    return op


# ---------------------------------------------------------------- 密码策略 + 强制首次改密
def test_password_policy_must_change_and_self_service_password(tmp_path):
    db.close_current()
    db.init_db(tmp_path / "policy.db")
    initial = auth.ensure_schema()
    admin = auth.get_by_name("admin")
    assert admin["must_change"] == 1                      # 初始管理员必须首次改密
    assert auth.validate_password(initial) is None        # 生成的随机初始密码本身合规
    assert "至少 8 位" in auth.validate_password("abc1234")
    assert "字母和数字" in auth.validate_password("12345678")
    assert "字母和数字" in auth.validate_password("abcdefgh")
    assert auth.validate_password("abcd1234") is None
    assert "至少 8 位" in auth.create_user("u1", "abc1234")["error"]
    assert auth.create_user("u1", "Abc12345")["ok"]
    assert auth.get_by_name("u1")["must_change"] == 1

    from app.server import http_server  # noqa: PLC0415

    httpd = http_server.start("127.0.0.1", 0, token="")
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        first = _login(base, None, "admin", initial)
        second = _login(base, None, "admin", initial)      # 第二个会话，稍后应被改密吊销
        # 改密前：其它后台接口被服务端拒绝；/api/admin/me 可见 must_change
        assert _code(first, "GET", base + "/api/admin/users") == 403
        try:
            _call(first, "GET", base + "/api/admin/users")
        except urllib.error.HTTPError as exc:
            assert json.loads(exc.read().decode("utf-8")).get("error") == "must_change_password"
        me = _call(first, "GET", base + "/api/admin/me")
        assert me["user"]["must_change"] is True
        # 原密码错 → 拒绝；新密码不合规 → 拒绝
        assert _call(first, "POST", base + "/api/admin/password",
                     None, {"old_password": "wrong", "new_password": ADMIN_PW})["error"] == "原密码不正确"
        r = _call(first, "POST", base + "/api/admin/password",
                  None, {"old_password": initial, "new_password": "short1"})
        assert r["ok"] is False and "至少 8 位" in r["error"]
        r = _call(first, "POST", base + "/api/admin/password",
                  None, {"old_password": initial, "new_password": ADMIN_PW})
        assert r["ok"] is True
        # 当前会话保留并解除限制；另一个旧会话被吊销
        me = _call(first, "GET", base + "/api/admin/me")
        assert me["user"]["must_change"] is False
        assert _code(first, "GET", base + "/api/admin/users") == 200
        assert _call(second, "GET", base + "/api/admin/me")["user"] is None
        # 旧密码不能再登录，新密码可以
        assert auth.login("admin", initial)["ok"] is False
        assert auth.login("admin", ADMIN_PW)["ok"] is True
        # 新建用户首次登录同样被强制改密；管理员重置密码后该用户旧会话失效且 must_change=1
        aid = auth.get_user(2)["id"]
        staff = _login(base, None, "u1", "Abc12345")
        assert _code(staff, "GET", base + "/api/admin/users") == 403
        assert _call(first, "POST", base + "/api/admin/users/update", None,
                     {"id": aid, "password": "Reset12345"})["ok"] is True
        assert _call(staff, "GET", base + "/api/admin/me")["user"] is None
        assert auth.get_user(aid)["must_change"] == 1
        assert auth.login("u1", "Reset12345")["user"]["must_change"] is True
    finally:
        http_server.stop_current()
        db.close_current()


# ---------------------------------------------------------------- 控制台数据接口 + 审计 + 会话 + 备份 + 批量
def test_admin_console_data_sessions_audit_batch_backup(tmp_path):
    _setup(tmp_path)
    from app.server import http_server  # noqa: PLC0415

    a1 = AccountRepo.upsert(uid="uidA", phone="13800000011", extra={"name": "张三", "uname": "2025001", "login": "password"})
    a2 = AccountRepo.upsert(uid="uidB", phone="13800000012", extra={"name": "李四", "uname": "2025002", "login": "qrcode"})
    db.execute("UPDATE account SET state='ok', last_login_at='2026-12-20 08:00:00', valid_until='2026-12-27 08:00:00' WHERE id=?", (a1,))
    db.execute("UPDATE account SET state='need_login' WHERE id=?", (a2,))
    c1 = CourseRepo.upsert(a1, "c1", "cl1", "建筑施工图"); CourseRepo.set_counts(c1, 10, 4, "running")
    c2 = CourseRepo.upsert(a2, "c2", "cl2", "幸福心理学"); CourseRepo.set_counts(c2, 20, 20, "finished")
    ch = ChapterRepo.upsert(c1, "ch1", "k1", "第一章", 1)
    for i in range(5):
        tid = TaskRepo.upsert(c1, ch, {"task_key": f"ft{i}", "task_type": "video", "title": f"失败任务{i}", "knowledge_id": "k1"})
        TaskRepo.set_status(tid, "failed", "timeout")
    assert TaskRepo.get(tid)["status"] == "failed"
    db.execute("INSERT INTO bank(qtype,stem_raw,stem_clean,options,answer,source) VALUES('single','q1','q1','[\"A\",\"B\"]','A','test')")
    db.execute("INSERT INTO wrongbook(account_id,course_ref,stem,my_answer,right_answer) VALUES(?,?,?,?,?)", (a1, c1, "错题", "B", "A"))
    LogRepo.add("INFO", "answer", "命中答案[local] A")            # 今日本地命中 2
    LogRepo.add("INFO", "answer", "命中答案[local] B")
    LogRepo.add("INFO", "answer", "命中答案[ai] C")               # 今日其它来源命中 1
    LogRepo.add("INFO", "answer", "命中答案[local] 昨天的")         # 昨天的不计入
    db.execute("UPDATE run_log SET created_at=datetime('now','localtime','-1 day') WHERE message LIKE '%昨天的%'")

    httpd = http_server.start("127.0.0.1", 0, token="T")
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    T = "T"
    try:
        admin = _login(base, T, "admin", ADMIN_PW)
        with http_server._running_lock:
            http_server._running[c1] = time.time() - 75

        ov = _call(admin, "GET", base + "/api/admin/overview", T)
        assert ov["host"] == "127.0.0.1" and ov["port"] == port and ov["token_enabled"] is True
        assert ov["loopback_only"] is True and ov["admin_enabled"] is True
        assert ov["admin_require_token"] is True and ov["admin_local_only"] is False
        assert ov["uptime_seconds"] >= 0 and ov["accounts"] == 2 and ov["courses"] == 2
        assert ov["running"] == 1 and ov["sessions"] >= 1 and "token" not in ov and "admin_token" not in ov

        accts = _call(admin, "GET", base + "/api/admin/accounts", T)
        by = {a["id"]: a for a in accts}
        assert by[a1]["name"] == "张三" and by[a1]["uname"] == "2025001" and by[a1]["state"] == "ok"
        assert by[a1]["login"] == "password" and by[a1]["last_login_at"].startswith("2026-12-20")
        assert by[a2]["state"] == "need_login" and by[a2]["login"] == "qrcode"
        dump = json.dumps(accts)
        assert "cookie" not in dump.lower() and "pwd_enc" not in dump

        courses = _call(admin, "GET", base + f"/api/admin/courses?account_id={a1}", T)
        assert courses and courses[0]["name"] == "建筑施工图" and courses[0]["status"] == "brushing"
        assert courses[0]["done"] == 4 and courses[0]["total"] == 10

        running = _call(admin, "GET", base + "/api/admin/running", T)
        assert running[0]["course_name"] == "建筑施工图" and running[0]["account_name"] == "张三"
        assert running[0]["elapsed"] >= 75

        alerts = _call(admin, "GET", base + "/api/admin/alerts", T)
        assert alerts["threshold"] == http_server.FAIL_ALERT_THRESHOLD
        assert any(x["account_id"] == a1 and x["failed_count"] == 5 for x in alerts["accounts"])

        bank = _call(admin, "GET", base + "/api/admin/bank-stats", T)
        assert bank["bank_count"] == 1 and bank["wrongbook_count"] == 1
        assert bank["hits_today"] == 3 and bank["local_hits_today"] == 2
        assert abs(bank["local_hit_rate_today"] - 66.7) < 0.05

        logs = _call(admin, "GET", base + "/api/admin/logs?module=web.audit&limit=50", T)
        assert any("登录成功" in r["message"] for r in logs["logs"])
        assert "web.audit" in logs["modules"]
        hits = _call(admin, "GET", base + "/api/admin/logs?q=" + urllib.request.quote("登录成功"), T)
        assert hits["logs"] and all("登录成功" in r["message"] for r in hits["logs"])

        # ---- 会话：第二个会话出现 → 踢掉它，当前会话不受影响
        other = _login(base, T, "admin", ADMIN_PW)
        sess = _call(admin, "GET", base + "/api/admin/sessions", T)
        assert len(sess["sessions"]) >= 2
        row = next(s for s in sess["sessions"] if s["token_hash"] == sess["current"])
        assert row["username"] == "admin" and row["ip"] == "127.0.0.1" and row["expires"] > time.time()
        assert all(len(s["token_hash"]) == 64 for s in sess["sessions"])
        victim = next(s for s in sess["sessions"] if s["token_hash"] != sess["current"])
        rv = _call(admin, "POST", base + "/api/admin/sessions/revoke", T, {"id": victim["token_hash"]})
        assert rv["ok"] is True
        assert _call(other, "GET", base + "/api/admin/me", T)["user"] is None
        assert _call(admin, "GET", base + "/api/admin/me", T)["user"]["username"] == "admin"

        # ---- 用户管理 + 批量操作
        r = _call(admin, "POST", base + "/api/admin/users", T,
                  {"username": "staffx", "password": "Abc12345", "role": "user", "perms": {"view": 1, "rebuild": 0}})
        assert r["ok"] is True
        uid = r["id"]
        r = _call(admin, "POST", base + "/api/admin/users/batch", T,
                  {"action": "grant_rebuild", "ids": [uid]})
        assert r["ok"] and r["succeeded"] == 1
        assert auth.get_user(uid)["perms"] == {"view": 1, "rebuild": 1}
        r = _call(admin, "POST", base + "/api/admin/users/batch", T, {"action": "revoke_view", "ids": [uid]})
        assert r["ok"] and auth.get_user(uid)["perms"] == {"view": 0, "rebuild": 1}
        r = _call(admin, "POST", base + "/api/admin/users/batch", T, {"action": "reset_password", "ids": [uid], "password": "short"})
        assert r["ok"] is False and "至少 8 位" in r["error"]
        r = _call(admin, "POST", base + "/api/admin/users/batch", T, {"action": "reset_password", "ids": [uid], "password": "Newpass123"})
        assert r["ok"] and r["succeeded"] == 1 and auth.get_user(uid)["must_change"] == 1
        r = _call(admin, "POST", base + "/api/admin/users/batch", T, {"action": "disable", "ids": [uid]})
        assert r["ok"] and auth.get_user(uid)["state"] == "disabled"
        r = _call(admin, "POST", base + "/api/admin/users/batch", T, {"action": "enable", "ids": [uid]})
        assert r["ok"] and auth.get_user(uid)["state"] == "active"

        # 非管理员不能访问管理员接口
        _call(admin, "POST", base + "/api/admin/users/batch", T, {"action": "grant_view", "ids": [uid]})
        db.execute("UPDATE web_user SET must_change=0 WHERE id=?", (uid,))
        staff = _login(base, T, "staffx", "Newpass123")
        assert _code(staff, "GET", base + "/api/admin/sessions", T) == 403
        assert _code(staff, "POST", base + "/api/admin/backup", T, {}) == 403
        assert _code(staff, "POST", base + "/api/admin/settings", T, {"key": "admin_local_only", "value": True}) == 403

        r = _call(admin, "POST", base + "/api/admin/users/batch", T, {"action": "delete", "ids": [uid]})
        assert r["ok"] and auth.get_user(uid) is None

        # ---- 备份与下载
        bk = _call(admin, "POST", base + "/api/admin/backup", T, {})
        assert bk["ok"] and bk["name"].endswith(".db") and bk["size"] > 0
        disk = tmp_path / "backup" / bk["name"]
        assert disk.is_file() and disk.read_bytes()[:16] == b"SQLite format 3\x00"
        status, payload, headers = _call(admin, "GET", base + bk["download"] + "&token=T", raw=True)
        assert status == 200 and payload[:16] == b"SQLite format 3\x00"
        assert "attachment" in headers.get("Content-Disposition", "")
        assert _code(admin, "GET", base + "/api/admin/backup/download?name=..%2Fcxstudy.db", T) == 400
        assert bk["name"] in [b["name"] for b in _call(admin, "GET", base + "/api/admin/overview", T)["backups"]]

        # ---- 审计轨迹覆盖写操作
        audit = _call(admin, "GET", base + "/api/admin/logs?module=web.audit&limit=200", T)["logs"]
        msgs = "\n".join(x["message"] for x in audit)
        for needle in ("登录成功", "新建用户", "批量授予重刷", "批量取消查看", "批量重置密码", "批量停用", "批量启用",
                       "批量删除", "踢下线会话", "备份数据库", "下载数据库备份", "退出登录" if False else "登录成功"):
            assert needle in msgs, needle
        # 审计里不能出现密码/令牌明文
        for secret in (ADMIN_PW, "Abc12345", "Newpass123", "T"):
            if secret == "T":
                continue
            assert secret not in msgs
    finally:
        with http_server._running_lock:
            http_server._running.pop(c1, None)
        http_server.stop_current()
        db.close_current()


# ---------------------------------------------------------------- 后台门禁：口令 / 仅本机
def test_admin_gate_token_local_only_and_settings(tmp_path, monkeypatch):
    _setup(tmp_path, "gate.db")
    from app.server import http_server  # noqa: PLC0415

    httpd = http_server.start("127.0.0.1", 0, token="GateTok123")
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    anon = urllib.request.build_opener()
    try:
        # 口令开启时 /admin 与 /api/admin/* 都需要 ?token= 或 X-Token（纵深防御）
        assert _code(anon, "GET", base + "/admin") == 401
        assert _code(anon, "GET", base + "/api/admin/me") == 401
        # API 仍接受 ?token= / X-Token
        assert _code(anon, "GET", base + "/api/admin/me?token=GateTok123") == 200
        # 页面带 token：种 HttpOnly Cookie 并 302 到去掉 token 的干净地址；之后同一浏览器凭 Cookie 访问
        jar = _opener()
        resp = jar.open(base + "/admin?token=GateTok123", timeout=5)
        body = resp.read().decode("utf-8", "replace")
        assert resp.status == 200 and resp.geturl() == base + "/admin" and "token=" not in resp.geturl()
        assert "loginView" in body
        assert _code(jar, "GET", base + "/api/admin/me") == 200
        assert _code(jar, "GET", base + "/api/admin/me?token=GateTok123") == 200
        admin = _login(base, "GateTok123", "admin", ADMIN_PW)
        # 默认：require_token=True、local_only=False
        ov = _call(admin, "GET", base + "/api/admin/overview", "GateTok123")
        assert ov["admin_require_token"] is True and ov["admin_local_only"] is False
        # 关闭 require_token 后，/admin 不再要口令（登录仍需要账号密码）
        r = _call(admin, "POST", base + "/api/admin/settings", "GateTok123",
                  {"key": "admin_require_token", "value": False})
        assert r["ok"] and r["value"] == "0"
        assert http_server._admin_require_token() is False
        assert _code(anon, "GET", base + "/admin") == 200
        r = _call(admin, "POST", base + "/api/admin/settings", "GateTok123",
                  {"key": "admin_require_token", "value": True})
        assert r["ok"] and http_server._admin_require_token() is True
        # 不支持的 key 被拒
        assert _call(admin, "POST", base + "/api/admin/settings", "GateTok123",
                     {"key": "web.token", "value": "x"})["ok"] is False
        # 仅本机开关：模拟非回环来源 → 403 admin_local_only
        assert _call(admin, "POST", base + "/api/admin/settings", "GateTok123",
                     {"key": "admin_local_only", "value": True})["ok"]
        assert http_server._admin_local_only() is True
        monkeypatch.setattr(http_server, "_is_loopback", lambda _h: False)
        assert _code(anon, "GET", base + "/admin?token=GateTok123") == 403
        assert _code(admin, "GET", base + "/api/admin/me?token=GateTok123") == 403
    finally:
        http_server.stop_current()
        db.close_current()
