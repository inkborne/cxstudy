# -*- coding: utf-8 -*-
"""后台账号体系：登录、锁定递增、角色权限、管理员不可删、HTTP 失败锁定。"""

from __future__ import annotations

import http.cookiejar
import json
import os
import urllib.error
import urllib.request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.core import db  # noqa: E402
from app.server import auth  # noqa: E402


def _fresh(tmp_path, name="admin_auth.db") -> str:
    db.close_current()
    db.init_db(tmp_path / name)
    password = auth.ensure_schema() or auth.take_bootstrap_password() or ""
    assert password
    return password


def test_default_admin_and_login(tmp_path):
    password = _fresh(tmp_path)
    assert password != "admin123"
    assert any(u["username"] == "admin" and u["role"] == "admin"
               for u in auth.list_users())
    r = auth.login("admin", password)
    assert r["ok"] and r["user"]["role"] == "admin"
    bad = auth.login("admin", "wrong")
    assert bad["ok"] is False and "还可尝试" in bad["error"]


def test_lockout_escalates_5_then_10_minutes(tmp_path):
    _fresh(tmp_path)
    for _ in range(5):
        auth.login("admin", "wrong")
    u = auth.get_by_name("admin")
    assert u["lock_level"] == 1
    # 解锁时间人为过期，再错 5 次 -> 二级 10 分钟
    db.execute("UPDATE web_user SET lock_until=0, fail_count=0 WHERE id=?", (u["id"],))
    for _ in range(5):
        auth.login("admin", "wrong")
    u2 = auth.get_by_name("admin")
    assert u2["lock_level"] == 2
    remain = u2["lock_until"] - __import__("time").time()
    assert 590 <= remain <= 610          # ≈10 分钟


def test_role_and_permission_management(tmp_path):
    _fresh(tmp_path)
    assert auth.create_user("staff", "Abc12345", perms={"view": 1, "rebuild": 0})["ok"]
    assert auth.create_user("staff", "Abc12345")["ok"] is False   # 重名
    uid = [u["id"] for u in auth.list_users() if u["username"] == "staff"][0]

    assert auth.update_user(uid, role="admin")["ok"]
    assert auth.get_user(uid)["role"] == "admin"
    assert auth.update_user(uid, role="user")["ok"] is False
    assert auth.get_user(uid)["role"] == "admin"

    assert auth.create_user("staff2", "Abc12345", perms={"view": 1, "rebuild": 0})["ok"]
    uid2 = [u["id"] for u in auth.list_users() if u["username"] == "staff2"][0]
    assert auth.update_user(uid2, perms={"view": 0, "rebuild": 1})["ok"]
    staff = [u for u in auth.list_users() if u["id"] == uid2][0]
    assert staff["perms"] == {"view": 0, "rebuild": 1}

    admin_id = [u["id"] for u in auth.list_users() if u["role"] == "admin"][0]
    assert auth.delete_user(admin_id)["ok"] is False            # 管理员不可删
    assert auth.update_user(admin_id, state="disabled")["ok"] is False
    assert auth.delete_user(uid2)["ok"] is True


def test_session_perms_live_refresh(tmp_path):
    _fresh(tmp_path)
    auth.create_user("staff2", "Abc12345", perms={"view": 1})
    tok = auth.login("staff2", "Abc12345")["token"]
    assert auth.check_perm(auth.session(tok), "view") is True
    uid = [u["id"] for u in auth.list_users() if u["username"] == "staff2"][0]
    auth.update_user(uid, perms={"view": 0})
    assert auth.check_perm(auth.session(tok), "view") is False   # 立即失效
    auth.update_user(uid, state="disabled")
    assert auth.session(tok) is None                             # 停用即踢


def test_admin_toggle_switch_off(tmp_path):
    """网页后台总开关：关掉后 /admin 与 /api/admin/* 都 404。"""
    _fresh(tmp_path, "admin_toggle.db")
    from app.core.repo import ConfigRepo  # noqa: PLC0415

    from app.server.http_server import start  # noqa: PLC0415

    httpd = start("127.0.0.1", 0, token="")
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        assert urllib.request.urlopen(base + "/admin", timeout=5).status == 200
        ConfigRepo.set("web.admin_enabled", "0")
        for path in ("/admin", "/api/admin/me"):
            try:
                urllib.request.urlopen(base + path, timeout=5)
                raise AssertionError(f"关闭后 {path} 应 404")
            except urllib.error.HTTPError as exc:
                assert exc.code == 404
        ConfigRepo.set("web.admin_enabled", "1")
        assert urllib.request.urlopen(base + "/admin", timeout=5).status == 200
    finally:
        httpd.shutdown()
        httpd.server_close()
        db.close_current()


def test_http_admin_login_and_perm_isolation(tmp_path):
    admin_password = _fresh(tmp_path)
    auth.create_user("staff3", "Abc12345", perms={"view": 1})
    # 新密码策略下新建用户/初始管理员都带 must_change=1；这里模拟已完成首次改密
    db.execute("UPDATE web_user SET must_change=0")

    from app.server.http_server import start  # noqa: PLC0415

    httpd = start("127.0.0.1", 0, token="")
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"

    def opener():
        return urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def post(op, path, body):
        req = urllib.request.Request(
            base + path, data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        return json.loads(op.open(req, timeout=5).read())

    def code(op, path):
        try:
            op.open(base + path, timeout=5)
            return 200
        except urllib.error.HTTPError as exc:
            return exc.code

    try:
        html = urllib.request.urlopen(base + "/admin", timeout=5).read().decode()
        assert "后台管理" in html

        staff = opener()
        assert post(staff, "/api/admin/login",
                    {"username": "staff3", "password": "Abc12345"})["ok"]
        assert code(staff, "/api/admin/users") == 403        # 普通用户不能管用户
        assert code(staff, "/api/admin/accounts") == 200     # 有 view 权限

        admin = opener()
        assert post(admin, "/api/admin/login",
                    {"username": "admin", "password": admin_password})["ok"]
        assert code(admin, "/api/admin/users") == 200
    finally:
        httpd.shutdown()
        httpd.server_close()
        db.close_current()


def test_port_change_is_admin_only(tmp_path):
    """端口只归管理员：学员旧接口已删除、未登录 401、普通用户 403。"""
    _fresh(tmp_path, "port_gate.db")
    auth.create_user("staffp", "Abc12345", perms={"view": 1})
    db.execute("UPDATE web_user SET must_change=0")

    from app.server.http_server import start  # noqa: PLC0415

    httpd = start("127.0.0.1", 0, token="")
    port = httpd.server_address[1]
    base = f"http://127.0.0.1:{port}"

    def opener():
        return urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def post(op, path, body):
        req = urllib.request.Request(
            base + path, data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        return json.loads(op.open(req, timeout=5).read())

    try:
        # 学员端旧接口不再存在
        try:
            urllib.request.urlopen(base + "/api/port?port=18888", timeout=5)
            raise AssertionError("/api/port 应已删除")
        except urllib.error.HTTPError as exc:
            assert exc.code == 404
        # 未登录 401
        try:
            post(opener(), "/api/admin/port", {"port": 18888})
            raise AssertionError("未登录应 401")
        except urllib.error.HTTPError as exc:
            assert exc.code == 401
        # 普通用户 403
        staff = opener()
        post(staff, "/api/admin/login",
             {"username": "staffp", "password": "Abc12345"})
        try:
            post(staff, "/api/admin/port", {"port": 18888})
            raise AssertionError("普通用户应 403")
        except urllib.error.HTTPError as exc:
            assert exc.code == 403
    finally:
        httpd.shutdown()
        httpd.server_close()
        db.close_current()
