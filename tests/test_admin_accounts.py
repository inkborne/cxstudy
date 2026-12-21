# -*- coding: utf-8 -*-
"""网页后台「账号管理」：添加账号（学习通账号密码登录 + 自动同步课程列表）、同步、删除，异步任务与权限。"""

from __future__ import annotations

import http.cookiejar
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.core import db  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo  # noqa: E402
from app.server import auth  # noqa: E402

ADMIN_PW = "Admin12345"


def _fresh(tmp_path, name="admin_accounts.db"):
    db.close_current()
    db.init_db(tmp_path / name)
    return auth.ensure_schema()


def _opener():
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def _request(opener, method, url, body=None, token=None):
    headers = {}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["X-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with opener.open(req, timeout=15) as r:
            raw = r.read()
            return r.status, (json.loads(raw.decode("utf-8")) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(raw)
        except Exception:  # noqa: BLE001
            return exc.code, {"raw": raw}


def _login(opener, abase, username, password):
    opener.open(abase + "/admin?token=T", timeout=5).read()
    st, res = _request(opener, "POST", abase + "/api/admin/login", {"username": username, "password": password})
    assert st == 200 and res.get("ok"), res


def _wait_job(opener, abase, jid, timeout=8.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        st, job = _request(opener, "GET", abase + "/api/admin/accounts/job?id=" + urllib.parse.quote(jid))
        assert st == 200, (st, job)
        if job.get("state") != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish in time: " + jid)


class FakeSession:
    def __init__(self, account_id: int):
        self.account_id = account_id
        self.closed = False

    def close(self):
        self.closed = True


def _patch_fakes(monkeypatch):
    """把学习通网络登录与课程同步替换成离线假实现（只写本地库）。"""
    import app.engines.account as acc_mod  # noqa: PLC0415
    import app.engines.course as course_mod  # noqa: PLC0415

    state = {"sync_calls": [], "login_calls": []}

    def fake_login(phone, password, remark=""):
        state["login_calls"].append((phone, password, remark))
        if phone == "13800009999":
            return {"ok": False, "message": "需要验证码", "need_captcha": True, "session": None}
        if phone == "13800008888":
            return {"ok": False, "message": "密码错误", "need_captcha": False, "session": None}
        uid = "uid-" + phone
        aid = AccountRepo.upsert(uid=uid, phone=phone, remark=remark or "新同学", cookies={"_uid": uid},
                                 state="online", extra={"name": "新同学", "uname": "2025600001",
                                                        "login": "password", "phone": phone})
        return {"ok": True, "message": "登录成功", "need_captcha": False,
                "session": FakeSession(int(aid)), "verify": True}

    class FakeCourseSync:
        def __init__(self, session):
            self.session = session

        def sync_courses(self, include_finished=False):
            aid = int(self.session.account_id)
            state["sync_calls"].append(aid)
            cref = CourseRepo.upsert(aid, f"c-new-{aid}", f"cl-new-{aid}", "新同步课程")
            CourseRepo.set_counts(cref, 10, 0, "running")
            return [{"id": cref, "name": "新同步课程"}]

    monkeypatch.setattr(acc_mod.account_manager, "login_with_password", fake_login)
    monkeypatch.setattr(course_mod, "CourseSync", FakeCourseSync)
    return state


# ---------------------------------------------------------------- 完整流程：添加（自动同步）→ 再同步 → 删除
def test_admin_add_account_auto_sync_then_resync_and_delete(tmp_path, monkeypatch):
    from app.server import http_server  # noqa: PLC0415

    initial = _fresh(tmp_path, "accounts_flow.db")
    assert auth.change_own_password(1, initial, ADMIN_PW)["ok"]
    state = _patch_fakes(monkeypatch)
    http_server.start("127.0.0.1", 0, token="T", admin_port=0)
    abase = f"http://127.0.0.1:{http_server.get_admin_port()}"
    try:
        jar = _opener()
        _login(jar, abase, "admin", ADMIN_PW)

        # ---- 添加账号：立即返回 job；后台线程登录 + 入库 + 自动同步课程列表 ----
        st, res = _request(jar, "POST", abase + "/api/admin/accounts/add",
                           {"phone": "13800005001", "password": "pw-123456", "remark": "2025级 测试"})
        assert st == 200 and res["ok"] and res["state"] == "running" and res["job"]
        job = _wait_job(jar, abase, res["job"])
        assert job["state"] == "done", job
        assert job["account_id"] and job["courses"] == 1 and job["sync_ok"] is True
        assert "已添加" in job["message"] and "已同步 1 门课程" in job["message"] and "新同学" in job["message"]
        aid = int(job["account_id"])
        rec = AccountRepo.get(aid)
        assert rec and rec["phone"] == "13800005001" and rec["uid"] == "uid-13800005001"
        assert rec["remark"] == "2025级 测试"
        # 课程列表已经落库（可直接在学生端查到）
        names = [c["name"] for c in CourseRepo.list_for_account(aid)]
        assert names == ["新同步课程"]
        assert state["sync_calls"] == [aid] and state["login_calls"] == [("13800005001", "pw-123456", "2025级 测试")]

        # 后台账号列表出现新账号（只含公开字段，不含 Cookie/密码）
        st, accts = _request(jar, "GET", abase + "/api/admin/accounts")
        mine = next(a for a in accts if a["id"] == aid)
        assert mine["name"] == "新同学" and mine["uname"] == "2025600001" and mine["login"] == "password"
        assert "cookies" not in mine and "pwd_enc" not in json.dumps(mine)

        # ---- 再同步：同一个账号可重复同步；课程新增落库 ----
        st, res = _request(jar, "POST", abase + "/api/admin/accounts/sync", {"account_id": aid})
        assert st == 200 and res["ok"] and res["account_id"] == aid
        job2 = _wait_job(jar, abase, res["job"])
        assert job2["state"] == "done" and job2["courses"] == 1 and "共 1 门课程" in job2["message"]
        assert state["sync_calls"] == [aid, aid]

        # ---- 审计与运行日志留存（不含密码）----
        audits = [dict(r) for r in db.query("SELECT message, payload FROM run_log WHERE module='web.audit' ORDER BY id")]
        assert any("添加账号" in (a["message"] or "") and "13800005001" in (a["message"] or "") and "账号#" in (a["message"] or "") for a in audits)
        assert any("同步账号课程" in (a["message"] or "") and f"账号#{aid}" in (a["message"] or "") for a in audits)
        blob = json.dumps(audits, ensure_ascii=False)
        assert "pw-123456" not in blob
        logs = [dict(r) for r in db.query("SELECT message FROM run_log WHERE module != 'web.audit' ORDER BY id")]
        assert any("后台添加学习通账号成功" in (l["message"] or "") for l in logs)
        assert any("后台同步账号课程完成" in (l["message"] or "") for l in logs)

        # ---- 删除账号：级联清理本地会话/课程/任务；再查列表为空 ----
        st, res = _request(jar, "POST", abase + "/api/admin/accounts/delete", {"account_id": aid})
        assert st == 200 and res["ok"] and res["account_id"] == aid
        assert AccountRepo.get(aid) is None
        assert CourseRepo.list_for_account(aid) == []
        assert db.query_one("SELECT COUNT(*) AS n FROM task WHERE course_ref IN (SELECT id FROM course WHERE account_id=?)", (aid,))["n"] == 0
        st, accts = _request(jar, "GET", abase + "/api/admin/accounts")
        assert all(a["id"] != aid for a in accts)
        audits = [dict(r) for r in db.query("SELECT message FROM run_log WHERE module='web.audit' ORDER BY id")]
        assert any("删除学习通账号" in (a["message"] or "") and f"账号#{aid}" in (a["message"] or "") for a in audits)

        # ---- 任务查询：不存在的 job → 404 ----
        st, res = _request(jar, "GET", abase + "/api/admin/accounts/job?id=nope")
        assert st == 404 and res["error"] == "job_not_found"
    finally:
        http_server.stop_current()
        db.close_current()


# ---------------------------------------------------------------- 参数校验 / 登录失败分类 / 权限
def test_admin_account_validation_failures_and_permissions(tmp_path, monkeypatch):
    from app.server import http_server  # noqa: PLC0415

    initial = _fresh(tmp_path, "accounts_perm.db")
    assert auth.change_own_password(1, initial, ADMIN_PW)["ok"]
    auth.create_user("staffacc", "Staff12345", role="user", perms={"view": 1, "rebuild": 1})
    db.execute("UPDATE web_user SET must_change=0 WHERE username='staffacc'")
    existing = AccountRepo.upsert(uid="uid-old", phone="13800000001", extra={"name": "老账号", "uname": "2025000001", "login": "password"})
    CourseRepo.upsert(existing, "c-old", "cl-old", "已有课程")
    _patch_fakes(monkeypatch)
    http_server.start("127.0.0.1", 0, token="T", admin_port=0)
    abase = f"http://127.0.0.1:{http_server.get_admin_port()}"
    try:
        jar = _opener()
        _login(jar, abase, "admin", ADMIN_PW)

        # 未登录（口令门槛已过但没登录账号）→ 401
        anon = urllib.request.build_opener()
        assert _request(anon, "POST", abase + "/api/admin/accounts/add", {"phone": "13800005001", "password": "x"}, token="T")[0] == 401
        assert _request(anon, "POST", abase + "/api/admin/accounts/sync", {"account_id": existing}, token="T")[0] == 401
        assert _request(anon, "POST", abase + "/api/admin/accounts/delete", {"account_id": existing}, token="T")[0] == 401

        # 参数校验（同步返回 400/404，不入队）
        st, res = _request(jar, "POST", abase + "/api/admin/accounts/add", {"phone": "", "password": "x"})
        assert st == 400 and res["ok"] is False and res["error"] == "bad_phone"
        st, res = _request(jar, "POST", abase + "/api/admin/accounts/add", {"phone": "138 0000", "password": "x"})
        assert st == 400 and res["error"] == "bad_phone"
        st, res = _request(jar, "POST", abase + "/api/admin/accounts/add", {"phone": "13800005001", "password": ""})
        assert st == 400 and res["error"] == "bad_password"
        st, res = _request(jar, "POST", abase + "/api/admin/accounts/sync", {"account_id": 99999})
        assert st == 404 and res["ok"] is False and res["error"] == "account_not_found"
        st, res = _request(jar, "POST", abase + "/api/admin/accounts/delete", {"account_id": 99999})
        assert st == 404 and res["ok"] is False and res["error"] == "account_not_found"

        # 登录失败分类：需要验证码 → 提示去桌面端内置浏览器；密码错误 → 登录失败；均不入库
        st, res = _request(jar, "POST", abase + "/api/admin/accounts/add", {"phone": "13800009999", "password": "x"})
        job = _wait_job(jar, abase, res["job"])
        assert job["state"] == "error" and job["code"] == "need_captcha"
        assert "图形验证码" in job["message"] and "内置浏览器" in job["message"]
        st, res = _request(jar, "POST", abase + "/api/admin/accounts/add", {"phone": "13800008888", "password": "x"})
        job = _wait_job(jar, abase, res["job"])
        assert job["state"] == "error" and job["code"] == "login_failed" and "密码错误" in job["message"]
        assert AccountRepo.get(99999) is None and len(AccountRepo.list_public()) == 1

        # 普通用户（有 view + rebuild 权限）不可添加/同步/删除 → 403；仍可查看账号列表与任务状态
        staff = _opener()
        _login(staff, abase, "staffacc", "Staff12345")
        for path, payload in (("/api/admin/accounts/add", {"phone": "13800005001", "password": "x"}),
                              ("/api/admin/accounts/sync", {"account_id": existing}),
                              ("/api/admin/accounts/delete", {"account_id": existing})):
            st, res = _request(staff, "POST", abase + path, payload)
            assert st == 403 and res["error"] == "forbidden", (path, st, res)
        assert AccountRepo.get(existing) is not None
        st, accts = _request(staff, "GET", abase + "/api/admin/accounts")
        assert st == 200 and any(a["id"] == existing for a in accts)
        st, job = _request(staff, "GET", abase + "/api/admin/accounts/job?id=" + urllib.parse.quote(res.get("job", "nope") or "nope"))
        assert st in (200, 404)      # 普通用户可轮询任务状态（若该 job 存在）
    finally:
        http_server.stop_current()
        db.close_current()
