# -*- coding: utf-8 -*-
"""网页后台课程进度同步：单门课程「同步」与「同步全部进度」——从学习通拉章节/任务点并以服务端任务点数覆盖本地进度。"""

from __future__ import annotations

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


def _fresh(tmp_path, name="course_sync.db"):
    db.close_current()
    db.init_db(tmp_path / name)
    return auth.ensure_schema()


def _opener():
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def _req(opener, method, url, body=None, token=None):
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
    st, res = _req(opener, "POST", abase + "/api/admin/login", {"username": username, "password": password})
    assert st == 200 and res.get("ok"), res


def _wait_job(opener, abase, jid, timeout=10.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        st, job = _req(opener, "GET", abase + "/api/admin/accounts/job?id=" + urllib.parse.quote(jid))
        assert st == 200, (st, job)
        if job.get("state") != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish: " + jid)


class FakeSession:
    def __init__(self, aid):
        self.account_id = aid
        self.closed = False

    def close(self):
        self.closed = True


def _patch_sync(monkeypatch, progress=None, fail_refs=None, no_points_refs=None, gate=None, started=None):
    """离线假 CourseSync：只替换学习通网络调用；返回记录 sync_course_detail 调用顺序的列表。"""
    import app.engines.course as course_mod  # noqa: PLC0415

    calls: list[int] = []
    progress = progress or {}
    fail_refs = set(fail_refs or [])
    no_points_refs = set(no_points_refs or [])

    class FakeCourseSync:
        def __init__(self, session):
            self.session = session

        def sync_courses(self, include_finished=False):
            return []

        def sync_course_detail(self, course_ref, limit_chapters=0, force=False):
            calls.append(int(course_ref))
            if started is not None:
                started.set()
            if gate is not None:
                gate.wait(5)
            if int(course_ref) in fail_refs:
                return {"ok": False, "error": "会话已过期，请重新登录"}
            if int(course_ref) in no_points_refs:
                CourseRepo.set_counts(int(course_ref), 0, 0, "empty")
                return {"ok": True, "empty": True, "no_points": True, "chapters": 3, "tasks": 0}
            done, total = progress.get(int(course_ref), (5, 10))
            CourseRepo.set_counts(int(course_ref), int(total), int(done), "running")
            return {"ok": True, "chapters": 8, "tasks": 72}

    monkeypatch.setattr(course_mod, "CourseSync", FakeCourseSync)
    return calls


# ---------------------------------------------------------------- 单门课程「同步」
def test_admin_sync_single_course_progress(tmp_path, monkeypatch):
    from app.server import http_server  # noqa: PLC0415

    initial = _fresh(tmp_path, "sync_one.db")
    assert auth.change_own_password(1, initial, ADMIN_PW)["ok"]
    aid = AccountRepo.upsert(uid="uid-cs", phone="13800006001", extra={"name": "示例同学A", "uname": "2025000011", "login": "password"})
    c1 = CourseRepo.upsert(aid, "c1", "cl1", "园林工程技术")          # 0/0 无任务 → 未同步
    c_other = CourseRepo.upsert(aid, "c2", "cl2", "幸福心理学")
    CourseRepo.set_counts(c_other, 66, 7, "running")
    calls = _patch_sync(monkeypatch, progress={c1: (7, 66)})
    http_server.start("127.0.0.1", 0, token="T", admin_port=0)
    abase = f"http://127.0.0.1:{http_server.get_admin_port()}"
    try:
        jar = _opener()
        _login(jar, abase, "admin", ADMIN_PW)
        # 同步前：列表里是 未同步（0/0）
        st, courses = _req(jar, "GET", abase + f"/api/admin/courses?account_id={aid}")
        before = {c["id"]: c for c in courses}
        assert before[c1]["status"] == "unsynced" and before[c1]["total"] == 0
        # 点单门课程「同步」
        st, res = _req(jar, "POST", abase + "/api/admin/courses/sync", {"course_ref": c1})
        assert st == 200 and res["ok"] and res["course_ref"] == c1 and res["state"] == "running" and res["job"]
        job = _wait_job(jar, abase, res["job"])
        assert job["state"] == "done" and job["severity"] == "ok" and job["course_ref"] == c1
        assert job["done"] == 7 and job["total"] == 66 and job["chapters"] == 8 and job["tasks"] == 72
        assert "已同步学习通进度：7/66 任务点" in job["message"] and "园林工程技术" in job["message"]
        # 本地课程进度已被学习通服务端任务点数覆盖，状态从 未同步 → 进行中；另一门课未被触碰
        fresh = CourseRepo.get(c1)
        assert fresh["done_points"] == 7 and fresh["total_points"] == 66 and fresh["status"] == "running"
        assert CourseRepo.get(c_other)["done_points"] == 7 and CourseRepo.get(c_other)["total_points"] == 66
        st, courses = _req(jar, "GET", abase + f"/api/admin/courses?account_id={aid}")
        after = {c["id"]: c for c in courses}
        assert after[c1]["status"] == "running" and after[c1]["done"] == 7 and after[c1]["total"] == 66
        assert after[c1]["progress"] == 10.6       # 7/66 ≈ 10.6%，不再显示 —
        assert calls == [c1]
        # 学生端查课页同一份数据也变成真实进度
        st, look = _req(urllib.request.build_opener(), "GET", f"http://127.0.0.1:{http_server.get_port()}/api/lookup?account=2025000011")
        assert st == 200
        looked = {c["id"]: c for c in look["courses"]}
        assert looked[c1]["done"] == 7 and looked[c1]["total"] == 66 and looked[c1]["status"] == "running"
        # 审计与运行日志
        audits = [dict(r) for r in db.query("SELECT message FROM run_log WHERE module='web.audit' ORDER BY id")]
        assert any("同步课程进度" in (a["message"] or "") and "园林工程技术" in (a["message"] or "") and "7/66" in (a["message"] or "") for a in audits)
        logs = [dict(r) for r in db.query("SELECT message FROM run_log WHERE module != 'web.audit' ORDER BY id")]
        assert any("后台同步课程进度完成" in (l["message"] or "") and "园林工程技术" in (l["message"] or "") for l in logs)
    finally:
        http_server.stop_current()
        db.close_current()


# ---------------------------------------------------------------- 同步全部进度 + 部分失败/无任务点
def test_admin_sync_all_courses_progress_partial_failure(tmp_path, monkeypatch):
    from app.server import http_server  # noqa: PLC0415

    initial = _fresh(tmp_path, "sync_all.db")
    assert auth.change_own_password(1, initial, ADMIN_PW)["ok"]
    aid = AccountRepo.upsert(uid="uid-all", phone="13800006002", extra={"name": "示例同学A", "uname": "2025000012", "login": "password"})
    c1 = CourseRepo.upsert(aid, "a1", "b1", "园林工程技术")
    c2 = CourseRepo.upsert(aid, "a2", "b2", "工程计价与控制")
    c3 = CourseRepo.upsert(aid, "a3", "b3", "建筑材料与构造")
    c4 = CourseRepo.upsert(aid, "a4", "b4", "会话过期的课")
    calls = _patch_sync(monkeypatch, progress={c1: (7, 66), c2: (1, 11)}, fail_refs={c4}, no_points_refs={c3})
    http_server.start("127.0.0.1", 0, token="T", admin_port=0)
    abase = f"http://127.0.0.1:{http_server.get_admin_port()}"
    try:
        jar = _opener()
        _login(jar, abase, "admin", ADMIN_PW)
        st, res = _req(jar, "POST", abase + "/api/admin/courses/sync-all", {"account_id": aid})
        assert st == 200 and res["ok"] and res["account_id"] == aid and res["job"]
        job = _wait_job(jar, abase, res["job"])
        assert job["state"] == "done" and job["severity"] == "warn"
        assert job["total"] == 4 and job["current"] == 4
        assert job["done_courses"] == 3 and job["failed_courses"] == 1 and job["empty_courses"] == 1
        assert job["tasks"] == 72 + 72 and job["courses"] == 4
        assert "3/4 门课程" in job["message"] and "失败 1 门" in job["message"] and "会话过期的课" in job["message"]
        assert calls == [c1, c2, c3, c4]
        # 逐门落库：成功两门覆盖为服务端进度；无任务点 → empty；失败那门保持原状（未同步）
        assert CourseRepo.get(c1)["done_points"] == 7 and CourseRepo.get(c1)["total_points"] == 66
        assert CourseRepo.get(c2)["done_points"] == 1 and CourseRepo.get(c2)["total_points"] == 11
        assert CourseRepo.get(c3)["status"] == "empty"
        assert CourseRepo.get(c4)["total_points"] == 0 and CourseRepo.get(c4)["done_points"] == 0
        audits = [dict(r) for r in db.query("SELECT message FROM run_log WHERE module='web.audit' ORDER BY id DESC")]
        assert any("同步全部课程进度" in (a["message"] or "") and "3/4 门" in (a["message"] or "") for a in audits)
        # 该账号下没有课程时：任务直接 done + warn 提示先同步课程列表
        aid_empty = AccountRepo.upsert(uid="uid-empty", phone="13800006003", extra={"name": "空账号", "uname": "2025000013"})
        st, res = _req(jar, "POST", abase + "/api/admin/courses/sync-all", {"account_id": aid_empty})
        assert st == 200 and res["ok"]
        job = _wait_job(jar, abase, res["job"])
        assert job["state"] == "done" and job["severity"] == "warn" and "还没有课程" in job["message"]
    finally:
        http_server.stop_current()
        db.close_current()


# ---------------------------------------------------------------- 权限 / 校验 / 并发保护
def test_admin_course_sync_permissions_validation_and_concurrency(tmp_path, monkeypatch):
    from app.server import http_server  # noqa: PLC0415

    initial = _fresh(tmp_path, "sync_perm.db")
    assert auth.change_own_password(1, initial, ADMIN_PW)["ok"]
    auth.create_user("staffcs", "Staff12345", role="user", perms={"view": 1, "rebuild": 1})
    db.execute("UPDATE web_user SET must_change=0 WHERE username='staffcs'")
    aid = AccountRepo.upsert(uid="uid-p", phone="13800006004", extra={"name": "甲", "uname": "2025000014"})
    c1 = CourseRepo.upsert(aid, "p1", "q1", "并发测试课")
    calls = _patch_sync(monkeypatch, progress={c1: (2, 8)})
    http_server.start("127.0.0.1", 0, token="T", admin_port=0)
    abase = f"http://127.0.0.1:{http_server.get_admin_port()}"
    gate = threading.Event()
    started = threading.Event()
    try:
        jar = _opener()
        _login(jar, abase, "admin", ADMIN_PW)
        # 未登录 401
        anon = urllib.request.build_opener()
        assert _req(anon, "POST", abase + "/api/admin/courses/sync", {"course_ref": c1}, token="T")[0] == 401
        assert _req(anon, "POST", abase + "/api/admin/courses/sync-all", {"account_id": aid}, token="T")[0] == 401
        # 参数校验
        st, res = _req(jar, "POST", abase + "/api/admin/courses/sync", {"course_ref": 99999})
        assert st == 404 and res["ok"] is False and res["error"] == "course_not_found"
        st, res = _req(jar, "POST", abase + "/api/admin/courses/sync-all", {"account_id": 99999})
        assert st == 404 and res["ok"] is False and res["error"] == "account_not_found"
        # 普通用户（含 rebuild 权限）不可同步课程进度 → 403
        staff = _opener()
        _login(staff, abase, "staffcs", "Staff12345")
        assert _req(staff, "POST", abase + "/api/admin/courses/sync", {"course_ref": c1})[0] == 403
        assert _req(staff, "POST", abase + "/api/admin/courses/sync-all", {"account_id": aid})[0] == 403
        assert calls == [] and CourseRepo.get(c1)["total_points"] == 0

        # 并发：第一门课同步被 gate 卡住 → 同课程再次同步 409 already_syncing；同账号 sync-all 409 sync_running
        import app.engines.course as course_mod  # noqa: PLC0415

        class BlockingSync:
            def __init__(self, session):
                self.session = session

            def sync_courses(self, include_finished=False):
                return []

            def sync_course_detail(self, course_ref, limit_chapters=0, force=False):
                calls.append(int(course_ref))
                started.set()
                gate.wait(5)
                CourseRepo.set_counts(int(course_ref), 8, 2, "running")
                return {"ok": True, "chapters": 2, "tasks": 5}

        monkeypatch.setattr(course_mod, "CourseSync", BlockingSync)
        st, res = _req(jar, "POST", abase + "/api/admin/courses/sync", {"course_ref": c1})
        assert st == 200 and res["ok"]
        assert started.wait(3.0), "worker did not start"
        st, dup = _req(jar, "POST", abase + "/api/admin/courses/sync", {"course_ref": c1})
        assert st == 409 and dup["ok"] is False and dup["error"] == "already_syncing"
        st, dup = _req(jar, "POST", abase + "/api/admin/courses/sync-all", {"account_id": aid})
        assert st == 409 and dup["ok"] is False and dup["error"] == "sync_running"
        gate.set()
        job = _wait_job(jar, abase, res["job"])
        assert job["state"] == "done" and job["done"] == 2 and job["total"] == 8
        assert calls == [c1] and CourseRepo.get(c1)["total_points"] == 8 and CourseRepo.get(c1)["done_points"] == 2
        # 释放后可再次同步
        st, res = _req(jar, "POST", abase + "/api/admin/courses/sync", {"course_ref": c1})
        assert st == 200 and res["ok"]
        job = _wait_job(jar, abase, res["job"])
        assert job["state"] == "done"
    finally:
        gate.set()
        http_server.stop_current()
        db.close_current()
