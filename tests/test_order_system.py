# -*- coding: utf-8 -*-
"""自助下单系统：登录仅同步课程列表（不抓进度）、订单待审核、后台通过后同步所选课程并提交刷课、拒绝、HTTP 端口与隔离。"""

from __future__ import annotations

import http.client
import http.cookiejar
import json
import os
import time
import urllib.error
import urllib.request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.core import db  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, OrderRepo  # noqa: E402
from app.engines.account import account_manager  # noqa: E402
from app.engines.course import CourseSync  # noqa: E402
from app.server import auth  # noqa: E402
from app.orders import service as order_service  # noqa: E402
from app.orders import server as order_server  # noqa: E402

ADMIN_PW = "Admin12345"


def _fresh(tmp_path, name="orders.db"):
    db.close_current()
    db.init_db(tmp_path / name)
    order_service._tickets.clear()
    order_service._order_approving.clear()
    order_service.set_order_start_handler(None)
    return auth.ensure_schema()


def _seed():
    aid = AccountRepo.upsert(uid="u-order-1", phone="13800008888", remark="示例同学",
                             extra={"name": "示例同学", "uname": "2025000088", "pwd_enc": "ENC"},
                             state="online")
    c1 = CourseRepo.upsert(aid, "c1", "cl1", "高等数学", teacher="张老师", status="running")
    c2 = CourseRepo.upsert(aid, "c2", "cl2", "大学物理", teacher="李老师", status="running")
    c3 = CourseRepo.upsert(aid, "c3", "cl3", "已完成的课", teacher="王老师", status="finished")
    return aid, c1, c2, c3


class _FakeSession:
    def __init__(self, aid):
        self.account_id = aid
        self.record = AccountRepo.get(aid) or {}
        self.api = object()


def _wire_login(monkeypatch, aid, calls):
    def fake_login(phone, password, remark=""):
        calls.append(("login", phone, password))
        if password == "bad":
            return {"ok": False, "message": "账号或密码错误", "need_captcha": False, "session": None}
        if password == "captcha":
            return {"ok": False, "message": "需要验证", "need_captcha": True, "session": None}
        return {"ok": True, "message": "登录成功", "session": _FakeSession(aid), "need_captcha": False, "verify": True}

    def fake_sync_courses(self, include_finished=False):
        calls.append(("sync_courses",))
        return []

    def fake_sync_detail(self, course_ref, limit_chapters=0, force=False):
        calls.append(("sync_course_detail", int(course_ref)))
        return {"ok": True, "chapters": 2, "tasks": 3}

    monkeypatch.setattr(account_manager, "login_with_password", fake_login)
    monkeypatch.setattr(CourseSync, "sync_courses", fake_sync_courses)
    monkeypatch.setattr(CourseSync, "sync_course_detail", fake_sync_detail)


# ---------------------------------------------------------------- 服务层：登录只同步课程列表
def test_login_only_syncs_course_list_not_progress_and_disables_courses(tmp_path, monkeypatch):
    _fresh(tmp_path, "order_login.db")
    aid, c1, c2, c3 = _seed()
    calls = []
    _wire_login(monkeypatch, aid, calls)
    res = order_service.login_and_list("13800008888", "secret-pass", "127.0.0.1")
    assert res["ok"] is True and res["ticket"]
    assert calls == [("login", "13800008888", "secret-pass"), ("sync_courses",)]
    # 仅返回选课字段：绝对没有进度字段
    assert len(res["courses"]) == 3
    for c in res["courses"]:
        assert set(c.keys()) == {"course_ref", "name", "teacher", "status"}
        assert "progress" not in c and "done_points" not in c and "total_points" not in c
    # 登录查询课程后所有课程置为未启用，审核前不会被定时/手动刷课
    for ref in (c1, c2, c3):
        assert int(CourseRepo.get(ref)["enabled"]) == 0
    # 密码错误 / 验证码
    bad = order_service.login_and_list("13800008888", "bad")
    assert bad["ok"] is False and bad["error"] == "login_failed"
    cap = order_service.login_and_list("13800008888", "captcha")
    assert cap["ok"] is False and cap["error"] == "captcha_required" and "验证码" in cap["message"]
    # 空输入
    assert order_service.login_and_list("", "x")["error"] == "bad_phone"
    assert order_service.login_and_list("13800008888", "")["error"] == "bad_password"


def test_ticket_expiry_and_submit_validation(tmp_path, monkeypatch):
    _fresh(tmp_path, "order_submit.db")
    aid, c1, c2, c3 = _seed()
    other = AccountRepo.upsert(uid="u-other", phone="13800009999", state="online")
    c_other = CourseRepo.upsert(other, "cx", "clx", "别人的课")
    calls = []
    _wire_login(monkeypatch, aid, calls)
    res = order_service.login_and_list("13800008888", "pw")
    ticket = res["ticket"]
    # 课程不属于当前账号
    r = order_service.submit_order(ticket, [c_other])
    assert r["ok"] is False and r["error"] == "forbidden_course"
    # 空选择
    assert order_service.submit_order(ticket, [])["error"] == "no_courses"
    # 不存在的票据 / 过期票据
    assert order_service.submit_order("bad-ticket", [c1])["error"] == "ticket_expired"
    with order_service._tickets_lock:
        order_service._tickets[ticket]["ts"] = time.time() - order_service.ORDER_TTL - 5
    assert order_service.submit_order(ticket, [c1])["error"] == "ticket_expired"
    # 重新登录后正常下单（去重、快照）
    res = order_service.login_and_list("13800008888", "pw")
    ticket = res["ticket"]
    r = order_service.submit_order(ticket, [c1, c1, "bad", c2], "请优先刷数学", "127.0.0.1")
    assert r["ok"] is True
    order = r["order"]
    assert order["status"] == "pending" and order["course_count"] == 2
    assert order["courses"] == ["高等数学", "大学物理"]
    saved = OrderRepo.get_by_no(order["order_no"])
    assert saved["account_id"] == aid and saved["note"] == "请优先刷数学"
    assert all("progress" not in c and "done_points" not in c for c in saved["courses"])
    # 同账号已有待审核订单，禁止重复提交
    r2 = order_service.submit_order(ticket, [c1])
    assert r2["ok"] is False and r2["error"] == "pending_exists"
    # 学员只能查自己的订单
    mine = order_service.ticket_orders(ticket)
    assert mine["ok"] and len(mine["orders"]) == 1 and mine["orders"][0]["order_no"] == order["order_no"]


# ---------------------------------------------------------------- 审核：通过前需桌面端、通过后同步所选课程并提交刷课
def test_approve_requires_desktop_and_submits_selected_courses(tmp_path, monkeypatch):
    _fresh(tmp_path, "order_approve.db")
    aid, c1, c2, c3 = _seed()
    calls = []
    _wire_login(monkeypatch, aid, calls)
    res = order_service.login_and_list("13800008888", "pw")
    sub = order_service.submit_order(res["ticket"], [c1, c2])
    oid = OrderRepo.get_by_no(sub["order"]["order_no"])["id"]
    # 没有注册桌面端处理器 → 审核接口拒绝，订单仍待审核
    order_service.set_order_start_handler(None)
    r = order_service.approve_order(oid, "管理员A")
    assert r["ok"] is False and r["error"] == "desktop_not_running"
    assert OrderRepo.get(oid)["status"] == "pending"
    # 注册模拟桌面端处理器（真实 MainWindow 用 Qt Signal 排队到主线程）
    submitted = []
    order_service.set_order_start_handler(lambda units: submitted.append(list(units)))
    monkeypatch.setattr(order_service, "_worker_session", lambda aid_: _FakeSession(aid_))
    calls.clear()
    r = order_service.approve_order(oid, "管理员A")
    assert r["ok"] is True and r["state"] == "approving"
    deadline = time.time() + 5.0
    while OrderRepo.get(oid)["status"] == "pending" and time.time() < deadline:
        time.sleep(0.02)
    saved = OrderRepo.get(oid)
    assert saved["status"] == "approved" and saved["reviewed_by"] == "管理员A"
    assert saved["started_at"] and "已提交 2 门课程" in saved["review_remark"]
    # 审核阶段只对所选课程同步章节/任务点（非进度同步）
    assert ("sync_course_detail", c1) in calls and ("sync_course_detail", c2) in calls
    assert ("sync_course_detail", c3) not in calls and ("sync_courses",) not in calls
    # 提交给调度器的是所选两门课程
    assert len(submitted) == 1 and len(submitted[0]) == 2
    units = submitted[0]
    assert {u["course_ref"] for u in units} == {c1, c2}
    assert all(u["account_id"] == aid and u["account_label"] == "示例同学" for u in units)
    assert {u["course_name"] for u in units} == {"高等数学", "大学物理"}
    # 仅所选课程被启用，未选/已完成课程保持禁用
    assert int(CourseRepo.get(c1)["enabled"]) == 1 and int(CourseRepo.get(c2)["enabled"]) == 1
    assert int(CourseRepo.get(c3)["enabled"]) == 0
    # 运行日志记录（module=order）
    log = db.query_one("SELECT module, message FROM run_log WHERE module='order' ORDER BY id DESC LIMIT 1")
    assert "审核通过" in log["message"] and "已提交刷课 2 门" in log["message"]
    # 已通过订单不能再次审核
    assert order_service.approve_order(oid, "管理员A")["error"] == "bad_status"
    # 后台列表包含账号与课程信息
    listing = order_service.admin_list()
    item = next(x for x in listing["orders"] if x["id"] == oid)
    assert item["account_name"] == "示例同学" and item["account_uname"] == "2025000088"
    assert item["status"] == "approved" and item["course_count"] == 2


def test_reject_and_resubmit(tmp_path, monkeypatch):
    _fresh(tmp_path, "order_reject.db")
    aid, c1, c2, c3 = _seed()
    calls = []
    _wire_login(monkeypatch, aid, calls)
    res = order_service.login_and_list("13800008888", "pw")
    sub = order_service.submit_order(res["ticket"], [c2])
    oid = OrderRepo.get_by_no(sub["order"]["order_no"])["id"]
    r = order_service.reject_order(oid, "管理员A", "信息不完整")
    assert r["ok"] is True and r["state"] == "rejected"
    saved = OrderRepo.get(oid)
    assert saved["status"] == "rejected" and saved["reviewed_by"] == "管理员A"
    assert saved["review_remark"] == "信息不完整"
    assert order_service.approve_order(oid, "管理员A")["error"] == "bad_status"
    # 学员看到拒绝原因；允许再次下单
    mine = order_service.ticket_orders(res["ticket"])
    assert mine["orders"][0]["status"] == "rejected" and mine["orders"][0]["review_remark"] == "信息不完整"
    sub2 = order_service.submit_order(res["ticket"], [c1])
    assert sub2["ok"] is True


def test_order_rate_limiter_unit():
    from app.server.http_server import _order_rate_allow, _order_rate_reset  # noqa: PLC0415

    _order_rate_reset()
    try:
        assert all(_order_rate_allow("203.0.113.9", "login", 3, 600)[0] for _ in range(3))
        allowed, retry = _order_rate_allow("203.0.113.9", "login", 3, 600)
        assert allowed is False and retry >= 1
        # 其它 IP 不受影响
        assert _order_rate_allow("203.0.113.10", "login", 3, 600)[0] is True
    finally:
        _order_rate_reset()


# ---------------------------------------------------------------- HTTP：下单端口独立、公开页面与接口、后台审核 API
def _http_json(method, url, body=None, headers=None, opener=None, timeout=10):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    h = {"Content-Type": "application/json"} if body is not None else {}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    op = opener or urllib.request.build_opener()
    try:
        with op.open(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw.decode("utf-8")) if raw else None), dict(r.headers)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else None
        except Exception:  # noqa: BLE001
            payload = None
        return exc.code, payload, dict(exc.headers)


def test_http_order_port_login_submit_and_admin_review(tmp_path, monkeypatch):
    from app.server import http_server  # noqa: PLC0415

    initial = _fresh(tmp_path, "order_http.db")
    assert auth.change_own_password(1, initial, ADMIN_PW)["ok"]
    aid, c1, c2, c3 = _seed()
    calls = []
    _wire_login(monkeypatch, aid, calls)
    monkeypatch.setattr(order_service, "_worker_session", lambda aid_: _FakeSession(aid_))
    submitted = []
    order_service.set_order_start_handler(lambda units: submitted.append(list(units)))
    try:
        # 自助下单是独立服务（独立端口），查课服务只启动查课/后台/IP 管理
        http_server.start("127.0.0.1", 0, token="T", admin_port=0, notice_port=0)
        order_server.start("127.0.0.1", 0)
        sp, ap, np, op = (http_server.get_port(), http_server.get_admin_port(),
                          http_server.get_notice_port(), order_server.get_port())
        assert op and len({sp, ap, np, op}) == 4
        obase, abase, sbase = f"http://127.0.0.1:{op}", f"http://127.0.0.1:{ap}", f"http://127.0.0.1:{sp}"

        # 下单端口：页面可访问、带安全头；不暴露后台/查课接口
        req = urllib.request.Request(obase + "/")
        with urllib.request.urlopen(req, timeout=10) as r:
            html = r.read().decode("utf-8")
            assert r.status == 200 and "CxStudy 自助下单" in html
            csp = dict(r.headers).get("Content-Security-Policy", "")
            assert "frame-ancestors 'none'" in csp
        st, data, _ = _http_json("GET", obase + "/admin")
        assert st == 404 and data.get("error") == "not_found"
        st, data, _ = _http_json("POST", obase + "/api/admin/login", {"username": "admin", "password": ADMIN_PW})
        assert st == 404
        st, data, _ = _http_json("GET", obase + "/api/summary")
        assert st == 404
        # 独立审核后台页面（不在查课后台里）
        with urllib.request.urlopen(obase + "/review", timeout=10) as r:
            assert r.status == 200 and "审核后台" in r.read().decode("utf-8")
        # 查课端口与查课后台端口都不提供下单/审核接口
        st, _, _ = _http_json("POST", sbase + "/api/order/login", {"phone": "x", "password": "y"})
        assert st == 404
        jar_chk = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        st, _, _ = _http_json("POST", abase + "/api/order/login", {"phone": "x", "password": "y"}, headers={"X-Token": "T"}, opener=jar_chk)
        assert st == 404

        # 下单登录：只同步课程列表，返回课程无进度字段
        st, data, _ = _http_json("POST", obase + "/api/order/login", {"phone": "13800008888", "password": "pw"})
        assert st == 200 and data["ok"] is True
        ticket = data["ticket"]
        assert len(data["courses"]) == 3 and all("progress" not in c and "done_points" not in c for c in data["courses"])
        assert calls[-1] == ("sync_courses",)
        assert all(int(CourseRepo.get(r)["enabled"]) == 0 for r in (c1, c2, c3))
        st, bad, _ = _http_json("POST", obase + "/api/order/login", {"phone": "13800008888", "password": "bad"})
        assert st == 400 and bad["ok"] is False and "密码错误" in bad["message"]

        # 提交订单
        st, sub, _ = _http_json("POST", obase + "/api/order/submit", {"ticket": ticket, "course_refs": [c1, c2]})
        assert st == 200 and sub["ok"] is True and sub["order"]["status"] == "pending"
        oid = OrderRepo.get_by_no(sub["order"]["order_no"])["id"]
        st, dup, _ = _http_json("POST", obase + "/api/order/submit", {"ticket": ticket, "course_refs": [c1]})
        assert st == 409 and dup["error"] == "pending_exists"
        st, my, _ = _http_json("GET", obase + f"/api/order/status?ticket={ticket}")
        assert st == 200 and my["ok"] and len(my["orders"]) == 1

        # 独立审核后台：未登录不能看订单；普通账号（无）不能审核；管理员登录后审核
        st, denied, _ = _http_json("GET", obase + "/api/review/orders")
        assert st == 401 and denied["error"] == "login_required"
        jar = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        st, login_res, _ = _http_json("POST", obase + "/api/review/login",
                                      {"username": "admin", "password": ADMIN_PW}, opener=jar)
        assert st == 200 and login_res.get("ok") is True
        st, listing, _ = _http_json("GET", obase + "/api/review/orders", opener=jar)
        assert st == 200 and listing["ok"] and listing["desktop_ready"] is True
        assert any(x["id"] == oid and x["account_name"] == "示例同学" and x["status"] == "pending" for x in listing["orders"])
        st, r, _ = _http_json("POST", obase + "/api/review/orders/approve", {"order_id": oid}, opener=jar)
        assert st == 200 and r["ok"] is True
        deadline = time.time() + 5.0
        while OrderRepo.get(oid)["status"] == "pending" and time.time() < deadline:
            time.sleep(0.02)
        assert OrderRepo.get(oid)["status"] == "approved" and len(submitted) == 1 and len(submitted[0]) == 2
        st, listing, _ = _http_json("GET", obase + "/api/review/orders?status=approved", opener=jar)
        assert any(x["id"] == oid for x in listing["orders"])
        # 查课后台概览里不再出现订单/下单端口，也没有订单接口
        jar_chk = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        st, login_chk, _ = _http_json("POST", abase + "/api/admin/login",
                                      {"username": "admin", "password": ADMIN_PW}, headers={"X-Token": "T"}, opener=jar_chk)
        assert st == 200 and login_chk.get("ok") is True
        st, ov, _ = _http_json("GET", abase + "/api/admin/overview", headers={"X-Token": "T"}, opener=jar_chk)
        assert st == 200 and "order_port" not in ov and "order_enabled" not in ov and "orders_pending" not in ov
        st, no_route, _ = _http_json("GET", abase + "/api/admin/orders", headers={"X-Token": "T"}, opener=jar_chk)
        assert st == 404
        # 拒绝另一笔订单
        st, sub2, _ = _http_json("POST", obase + "/api/order/submit", {"ticket": ticket, "course_refs": [c2]})
        assert st == 200 and sub2["ok"] is True
        oid2 = OrderRepo.get_by_no(sub2["order"]["order_no"])["id"]
        st, rj, _ = _http_json("POST", obase + "/api/review/orders/reject",
                               {"order_id": oid2, "remark": "课程已修完"}, opener=jar)
        assert st == 200 and rj["ok"] is True and OrderRepo.get(oid2)["status"] == "rejected"
    finally:
        order_service.set_order_start_handler(None)
        order_server.stop()
        http_server.stop_current()
        db.close_current()


def test_mainwindow_order_slot_submits_units_to_scheduler(tmp_path):
    """后台审核线程 emit Qt Signal → 主线程槽 _on_order_units_approved → _submit_units(switch_tab=True)。"""
    _fresh(tmp_path, "order_slot.db")
    aid, c1, c2, c3 = _seed()
    from types import SimpleNamespace  # noqa: PLC0415
    from app.ui.main_window import MainWindow  # noqa: PLC0415

    class DummyWin:
        def __init__(self):
            self.reloaded = 0
            self.submitted = []
            self.status_text = ""
            self.status_label = SimpleNamespace(setText=lambda t: setattr(self, "status_text", t))

        def reload_accounts(self):
            self.reloaded += 1

        def _submit_units(self, units, *, switch_tab=True):
            self.submitted.append((list(units), switch_tab))
            return len(units)

        _on_order_units_approved = MainWindow._on_order_units_approved

    win = DummyWin()
    units = [
        {"account_id": aid, "course_ref": c1, "course_name": "高等数学", "account_label": "示例同学"},
        {"account_id": aid, "course_ref": c2, "course_name": "大学物理", "account_label": "示例同学"},
    ]
    win._on_order_units_approved(units)
    assert win.reloaded == 1 and len(win.submitted) == 1
    got, switch = win.submitted[0]
    assert switch is True and [u["course_ref"] for u in got] == [c1, c2]
    assert win.status_text == "后台审核通过，已提交 2 个课程任务"
    row = db.query_one("SELECT module, message FROM run_log WHERE module='order' ORDER BY id DESC LIMIT 1")
    assert "后台审核通过：已自动提交 2 个课程任务开始刷课" in row["message"]
    # 非 dict / 空列表安全忽略
    win._on_order_units_approved([])
    win._on_order_units_approved(["bad"])
    assert len(win.submitted) == 1
    db.close_current()
