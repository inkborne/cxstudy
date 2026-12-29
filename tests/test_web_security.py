# -*- coding: utf-8 -*-
"""内网服务安全加固回归：

- 默认只监听回环地址；监听非回环地址而口令为空时强制生成随机口令；
- 学员端名额 scope：/api/courses、/api/chapters、/api/running、/api/refresh 必须有权限会话或匹配的 scope；
- /api/rebuild 必须已登录后台账号且具备 rebuild 权限；
- 登录失败锁定封顶、超时衰减、登录成功重置；
- update_user 原子性（校验先于写入）+ db.transaction 回滚/提交；
- 初始管理员密码只交付一次、不在模块内留副本；
- 会话落库 + 滑动续期 + 过期清理；
- 访问日志落盘且 token/scope 打码；重刷异常落盘并写入 run_log。
"""

from __future__ import annotations

import http.cookiejar
import inspect
import json
import os
import time
import urllib.error
import urllib.request

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.core import db  # noqa: E402
from app.core.repo import AccountRepo, ChapterRepo, CourseRepo, LogRepo, TaskRepo  # noqa: E402
from app.engines.account import account_manager  # noqa: E402
from app.server import auth  # noqa: E402


def _fresh(tmp_path, name="sec.db"):
    db.close_current()
    db.init_db(tmp_path / name)
    return auth.ensure_schema()


def _opener():
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def _get_json(url, token=None, opener=None):
    req = urllib.request.Request(url)
    if token is not None:
        req.add_header("X-Token", token)
    return json.loads((opener or urllib.request.build_opener()).open(req, timeout=5).read())


def _post_json(url, body=None, token=None, opener=None):
    data = json.dumps(body).encode() if body is not None else b""
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    if token is not None:
        req.add_header("X-Token", token)
    return json.loads((opener or urllib.request.build_opener()).open(req, timeout=5).read())


# ---------------------------------------------------------------- P0-1 默认回环 + 强制口令
def test_server_defaults_to_loopback_and_forces_token_for_lan(tmp_path):
    from app.server import http_server  # noqa: PLC0415

    assert inspect.signature(http_server.start).parameters["host"].default == "127.0.0.1"
    assert http_server._is_loopback("127.0.0.1")
    assert http_server._is_loopback("localhost")
    assert http_server._is_loopback("::1")
    assert not http_server._is_loopback("0.0.0.0")
    assert not http_server._is_loopback("192.168.1.5")

    db.close_current()
    db.init_db(tmp_path / "loop.db")
    h = http_server.start("127.0.0.1", 0, token="")
    try:
        assert http_server.get_token() == ""      # 仅本机：可以不带口令
    finally:
        http_server.stop_current()

    h = http_server.start("0.0.0.0", 0, token="")  # 内网监听 + 留空 → 自动生成
    try:
        tok = http_server.get_token()
        assert len(tok) >= 16 and tok != ""
        port = h.server_address[1]
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/summary", timeout=5)
            raise AssertionError("内网监听自动生成口令后，无口令请求应 401")
        except urllib.error.HTTPError as exc:
            assert exc.code == 401
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/summary?token={tok}")
        assert urllib.request.urlopen(req, timeout=5).status == 200
    finally:
        http_server.stop_current()
        db.close_current()


def test_web_settings_page_defaults_to_loopback(tmp_path):
    db.close_current()
    db.init_db(tmp_path / "ui.db")
    from PySide6.QtWidgets import QApplication  # noqa: PLC0415

    QApplication.instance() or QApplication([])
    from app.ui.pages.web_settings_page import WebSettingsPage  # noqa: PLC0415

    page = WebSettingsPage()
    try:
        assert page.host.text() == "127.0.0.1"
        assert not hasattr(page, "token")
        assert not hasattr(page, "admin_port")
        assert not hasattr(page, "admin_url_label")
    finally:
        page.close()
        db.close_current()


# ---------------------------------------------------------------- P0-2 / P0-3 scope 归属 + 重刷权限
def _seed_two_accounts():
    aid1 = AccountRepo.upsert(uid="uid1", phone="13800000001",
                              extra={"name": "张三", "uname": "2024001"})
    aid2 = AccountRepo.upsert(uid="uid2", phone="13800000002",
                              extra={"name": "李四五", "uname": "2024002"})
    c1 = CourseRepo.upsert(aid1, "c1", "cl1", "课一")
    c2 = CourseRepo.upsert(aid2, "c2", "cl2", "课二")
    ch1 = ChapterRepo.upsert(c1, "ch1", "k1", "第一章", 1)
    TaskRepo.upsert(c1, ch1, {"task_key": "t1", "task_type": "document", "title": "x", "knowledge_id": "k1"})
    return aid1, aid2, c1, c2


def test_lookup_scope_binds_courses_chapters_and_running(tmp_path):
    from app.server import http_server  # noqa: PLC0415

    _fresh(tmp_path, "scope.db")
    aid1, aid2, c1, c2 = _seed_two_accounts()
    httpd = http_server.start("127.0.0.1", 0, token="T")
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        a = _get_json(base + "/api/lookup?account=2024001", token="T")
        b = _get_json(base + "/api/lookup?account=2024002", token="T")
        assert a["name"] == "张*" and a["masked"] is True and a["uid"] == ""
        assert b["name"] == "李**" and b["masked"] is True and b["uid"] == ""
        sa, sb = a["scope"], b["scope"]
        assert sa and sb and sa != sb

        # /api/courses：无 scope / 错 scope 一律 403；匹配 scope 才能拉自己的课程
        for q in ("?account_id=%d" % aid1, "?account_id=%d&scope=%s" % (aid2, sa),
                  "?account_id=%d&scope=%s" % (aid1, sb), "?account_id=%d&scope=bogus" % aid1):
            try:
                _get_json(base + "/api/courses" + q, token="T")
                raise AssertionError("越权拉课程应 403: " + q)
            except urllib.error.HTTPError as exc:
                assert exc.code == 403
        mine = _get_json(base + "/api/courses?account_id=%d&scope=%s" % (aid1, sa), token="T")
        assert [c["name"] for c in mine] == ["课一"]

        # /api/chapters：只能看 scope 所属账号的课程
        chs = _get_json(base + "/api/chapters?course_ref=%d&scope=%s" % (c1, sa), token="T")
        assert isinstance(chs, list) and len(chs) == 1
        for q in ("?course_ref=%d" % c1, "?course_ref=%d&scope=%s" % (c1, sb),
                  "?course_ref=%d&scope=%s" % (c2, sa), "?course_ref=%d&scope=bogus" % c1):
            try:
                _get_json(base + "/api/chapters" + q, token="T")
                raise AssertionError("越权拉章节应 403: " + q)
            except urllib.error.HTTPError as exc:
                assert exc.code == 403

        # /api/running：匿名不带 scope 什么都不给；scope 只看到自己的运行项
        with http_server._running_lock:
            http_server._running[c1] = time.time() - 3
            http_server._running[c2] = time.time() - 4
        try:
            assert _get_json(base + "/api/running", token="T") == []
            ra = _get_json(base + "/api/running?scope=" + sa, token="T")
            assert [r["course_ref"] for r in ra] == [c1]
            # 后台会话（有 view 权限）可看全部；用 admin 登录验证 reveal 也给完整姓名
            admin = _opener()
            pw = http_server.get_bootstrap_password()  # 已被 start 取走 → 用登录不现实；直接建一个 staff 带 view
            _ = pw
            auth.create_user("viewer", "Abc12345", role="user", perms={"view": 1})
            db.execute("UPDATE web_user SET must_change=0")
            assert _post_json(base + "/api/admin/login", {"username": "viewer", "password": "Abc12345"}, token="T", opener=admin)["ok"]
            allrun = _get_json(base + "/api/running", token="T", opener=admin)
            assert sorted(r["course_ref"] for r in allrun) == sorted([c1, c2])
            full = _get_json(base + "/api/lookup?account=2024002", token="T", opener=admin)
            assert full["name"] == "李四五" and full["uid"] == "uid2" and not full.get("masked")
            assert full["scope"]       # 后台会话查询同样签发 scope，可继续拉章节
        finally:
            with http_server._running_lock:
                http_server._running.pop(c1, None)
                http_server._running.pop(c2, None)

        # /api/refresh：别人的账号 403（在进入网络刷新之前就拒绝）
        try:
            _post_json(base + "/api/refresh?account_id=%d&scope=%s" % (aid2, sa), token="T")
            raise AssertionError("用 A 的 scope 刷新 B 的账号应 403")
        except urllib.error.HTTPError as exc:
            assert exc.code == 403
    finally:
        http_server.stop_current()
        db.close_current()


def test_rebuild_requires_logged_in_account_with_rebuild_permission(tmp_path, monkeypatch):
    from app.server import http_server  # noqa: PLC0415

    _fresh(tmp_path, "rebuild_gate.db")
    aid = AccountRepo.upsert(uid="uid9", phone="13800000009", extra={"name": "王五", "uname": "2024009"})
    CourseRepo.upsert(aid, "c9", "cl9", "课九")
    auth.create_user("viewer", "Abc12345", role="user", perms={"view": 1, "rebuild": 0})
    auth.create_user("operator", "Abc12345", role="user", perms={"view": 0, "rebuild": 1})
    auth.create_user("helper", "Abc12345", role="user", perms={"view": 1, "rebuild": 0})
    db.execute("UPDATE web_user SET must_change=0")   # 模拟三名用户都已完成首次改密
    called = []
    monkeypatch.setattr(http_server, "_rebuild", lambda cref: (called.append(cref) or {"ok": True, "started": True, "course_ref": cref}))
    httpd = http_server.start("127.0.0.1", 0, token="T")
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        # 只有共享口令、没有后台登录 → 401 login_required
        try:
            _post_json(base + "/api/rebuild?course_ref=9", token="T")
            raise AssertionError("匿名重刷应 401")
        except urllib.error.HTTPError as exc:
            assert exc.code == 401
            assert json.loads(exc.read().decode("utf-8")).get("error") == "login_required"

        def login(name):
            op = _opener()
            assert _post_json(base + "/api/admin/login", {"username": name, "password": "Abc12345"}, token="T", opener=op)["ok"]
            return op

        # 有查看权限但 rebuild 权限被管理员关掉 → 403，且根本没进 _rebuild
        viewer = login("viewer")
        try:
            _post_json(base + "/api/rebuild?course_ref=9", token="T", opener=viewer)
            raise AssertionError("无 rebuild 权限应 403")
        except urllib.error.HTTPError as exc:
            assert exc.code == 403
            assert json.loads(exc.read().decode("utf-8")).get("error") == "forbidden"
        assert called == []
        # 同一账号仍可正常使用查看类接口
        assert _get_json(base + "/api/courses?account_id=%d" % aid, token="T", opener=viewer)[0]["name"] == "课九"

        # 被授予 rebuild 权限的账号 → 放行
        operator = login("operator")
        r = _post_json(base + "/api/rebuild?course_ref=9", token="T", opener=operator)
        assert r["ok"] is True and called == [9]
        # 没有 view 权限的账号不能用查看类接口
        try:
            _get_json(base + "/api/courses?account_id=%d" % aid, token="T", opener=operator)
            raise AssertionError("无 view 权限应 403")
        except urllib.error.HTTPError as exc:
            assert exc.code == 403
    finally:
        http_server.stop_current()
        db.close_current()


# ---------------------------------------------------------------- P0-4 锁定策略
def test_lockout_is_capped_decays_and_resets_on_success(tmp_path):
    pw = _fresh(tmp_path, "lock.db")
    u = auth.get_by_name("admin")
    for _ in range(5):
        auth.login("admin", "wrong")
    u1 = auth.get_by_name("admin")
    assert u1["lock_level"] == 1
    assert 290 <= u1["lock_until"] - time.time() <= 305

    # 等级很高时单次锁定封顶 60 分钟（不再无限翻倍）
    db.execute("UPDATE web_user SET lock_level=9, fail_count=4, lock_until=0, last_fail=? WHERE id=?",
               (time.time(), u["id"]))
    r = auth.login("admin", "wrong")
    assert r.get("locked") and 3590 <= r["remain"] <= 3600
    assert auth.get_by_name("admin")["lock_level"] == 10

    # 超过 24 小时没有新失败 → 自动衰减清零：一次失败不再锁定，等级归零
    db.execute("UPDATE web_user SET lock_level=9, fail_count=4, lock_until=0, last_fail=? WHERE id=?",
               (time.time() - auth.LOCK_DECAY - 60, u["id"]))
    r = auth.login("admin", "wrong")
    assert not r.get("locked") and "还可尝试 4 次" in r["error"]
    u2 = auth.get_by_name("admin")
    assert u2["lock_level"] == 0 and u2["fail_count"] == 1

    # 正确登录：失败计数、锁定时间、锁定等级全部清零
    db.execute("UPDATE web_user SET lock_level=3, fail_count=4, lock_until=0, last_fail=? WHERE id=?",
               (time.time(), u["id"]))
    ok = auth.login("admin", pw)
    assert ok["ok"] is True
    u3 = auth.get_by_name("admin")
    assert (u3["lock_level"], u3["fail_count"], u3["lock_until"]) == (0, 0, 0.0)
    db.close_current()


# ---------------------------------------------------------------- P1-6 事务
def test_update_user_is_atomic_and_transaction_rolls_back(tmp_path):
    _fresh(tmp_path, "tx.db")
    assert auth.create_user("staff", "Abc12345", role="user", perms={"view": 1})["ok"]
    uid = [u["id"] for u in auth.list_users() if u["username"] == "staff"][0]

    # 角色 + 过短密码一起提交：报错且角色保持原样（以前 role 已先 UPDATE 并提交）
    res = auth.update_user(uid, role="admin", password="123")
    assert res["ok"] is False and "密码至少 8 位" in res["error"]
    u = auth.get_user(uid)
    assert u["role"] == "user" and u["perms"] == {"view": 1}

    assert auth.update_user(uid, role="admin", password="abcdef12")["ok"]
    u = auth.get_user(uid)
    assert u["role"] == "admin" and u["perms"].get("manage") == 1

    ins = ("INSERT INTO web_user(username,password,role,perms,state,created_at) VALUES(?,?,?,?,?,?)")
    with pytest.raises(RuntimeError):
        with db.transaction():
            db.execute(ins, ("txuser", "x", "user", "{}", "active", 0))
            db.execute(ins, ("txuser2", "x", "user", "{}", "active", 0))
            raise RuntimeError("boom")
    assert auth.get_by_name("txuser") is None and auth.get_by_name("txuser2") is None

    with db.transaction():
        db.execute(ins, ("txok", "x", "user", "{}", "active", 0))
    assert auth.get_by_name("txok") is not None
    db.close_current()


# ---------------------------------------------------------------- P0-5 初始密码
def test_bootstrap_password_delivered_once_and_not_retained(tmp_path):
    from app.server import http_server  # noqa: PLC0415

    db.close_current()
    db.init_db(tmp_path / "boot.db")
    pw = auth.ensure_schema()
    assert pw and auth._bootstrap_password is None
    assert auth.take_bootstrap_password() is None      # 模块里没有第二份明文

    # 全新库直接 start：第一次交付；模拟改端口二次 start 不再重复提示旧密码
    db.close_current()
    db.init_db(tmp_path / "boot2.db")
    httpd = http_server.start("127.0.0.1", 0, token="")
    try:
        first = http_server.get_bootstrap_password()
        assert first and http_server.get_bootstrap_password() == ""
    finally:
        http_server.stop_current()
    httpd = http_server.start("127.0.0.1", 0, token="")
    try:
        assert http_server.get_bootstrap_password() == ""
        assert auth.take_bootstrap_password() is None
        assert auth.login("admin", first)["ok"]
    finally:
        http_server.stop_current()
        db.close_current()


# ---------------------------------------------------------------- P1-9 会话落库
def test_sessions_persist_in_db_slide_and_expire(tmp_path):
    _fresh(tmp_path, "sess.db")
    auth.create_user("staff", "Abc12345", perms={"view": 1})
    tok = auth.login("staff", "Abc12345")["token"]
    assert not hasattr(auth, "_sessions")              # 不再有进程内会话表
    th = auth._token_hash(tok)
    row = db.query_one("SELECT * FROM web_session WHERE token_hash=?", (th,))
    assert row is not None and row["token_hash"] != tok
    assert tok not in row["token_hash"]                # 库里只存哈希，不存原始令牌
    s = auth.session(tok)
    assert s and s["username"] == "staff"
    tables = [r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type='table'")]
    assert "web_session" in tables                     # 服务重启后按同一 token 仍能从库里取到

    # 剩余不足一半 → 滑动续期到完整 TTL
    db.execute("UPDATE web_session SET expires=? WHERE token_hash=?", (time.time() + 60, th))
    s2 = auth.session(tok)
    assert s2["expires"] > time.time() + auth.SESSION_TTL - 120

    # 过期 → 失效并删行
    db.execute("UPDATE web_session SET expires=? WHERE token_hash=?", (time.time() - 5, th))
    assert auth.session(tok) is None
    assert db.query_one("SELECT 1 FROM web_session WHERE token_hash=?", (th,)) is None

    # 登出删行
    tok2 = auth.login("staff", "Abc12345")["token"]
    auth.logout(tok2)
    assert db.query_one("SELECT 1 FROM web_session WHERE token_hash=?", (auth._token_hash(tok2),)) is None

    # 删除用户级联清理会话
    uid = [u["id"] for u in auth.list_users() if u["username"] == "staff"][0]
    tok3 = auth.login("staff", "Abc12345")["token"]
    assert auth.delete_user(uid)["ok"]
    assert db.query_one("SELECT 1 FROM web_session WHERE token_hash=?", (auth._token_hash(tok3),)) is None
    db.close_current()


# ---------------------------------------------------------------- P1-7 日志
def test_access_log_written_and_secrets_redacted(tmp_path):
    from app.server import http_server  # noqa: PLC0415

    db.close_current()
    db.init_db(tmp_path / "log.db")
    secret = "s3cret-T0ken-xyz"
    httpd = http_server.start("127.0.0.1", 0, token=secret)
    try:
        port = httpd.server_address[1]
        urllib.request.urlopen(f"http://127.0.0.1:{port}/api/summary?token={secret}", timeout=5).read()
        try:
            urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/chapters?course_ref=1&scope=SCOPE-SECRET&token={secret}",
                timeout=5)
        except urllib.error.HTTPError:
            pass
    finally:
        http_server.stop_current()
    log = (tmp_path / "logs" / "web.log").read_text(encoding="utf-8")
    assert "/api/summary" in log and "token=***" in log
    assert "scope=***" in log
    assert secret not in log and "SCOPE-SECRET" not in log
    assert "web server started" in log
    db.close_current()


def test_rebuild_failure_is_logged_to_file_and_run_log(tmp_path, monkeypatch):
    from app.server import http_server  # noqa: PLC0415

    db.close_current()
    db.init_db(tmp_path / "rebuild_fail.db")
    auth.ensure_schema()
    aid = AccountRepo.upsert(uid="uidx", phone="13800000007", extra={"name": "赵六", "uname": "2024007"})
    cref = CourseRepo.upsert(aid, "cx", "clx", "课x")
    dummy = type("DummySession", (), {"closed": False, "close": lambda self: setattr(self, "closed", True)})()

    class FakeEngine:
        def __init__(self, session):
            self.session = session

        def run_course(self, ref):
            raise RuntimeError("boom-engine-detail")

        def close(self):
            pass

    import app.engines.study as study_mod  # noqa: PLC0415

    monkeypatch.setattr(study_mod, "StudyEngine", FakeEngine)
    monkeypatch.setattr(account_manager, "worker_session", lambda aid_: dummy)
    httpd = http_server.start("127.0.0.1", 0, token="")
    try:
        res = http_server._rebuild(cref)
        assert res["ok"] is True
        for _ in range(100):
            if cref not in http_server._running:
                break
            time.sleep(0.05)
        assert cref not in http_server._running
        assert dummy.closed is True
    finally:
        http_server.stop_current()
        db.close_current()
    log = (tmp_path / "logs" / "web.log").read_text(encoding="utf-8")
    assert "rebuild failed" in log and "boom-engine-detail" in log and "Traceback" in log
    rows = LogRepo.tail(20)
    assert any(r["module"] == "web" and r["level"] == "ERROR" and "boom-engine-detail" in r["message"] for r in rows)
