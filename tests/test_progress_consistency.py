# -*- coding: utf-8 -*-
"""总学习进度多端一致性 + 日志账号名：桌面顶部/运行监控/网页 summary/后台概览同一口径；日志带账号名。"""

from __future__ import annotations

import http.cookiejar
import json
import os
import urllib.request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.core import db  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, LogRepo  # noqa: E402
from app.server import auth  # noqa: E402

ADMIN_PW = "Admin12345"


def _fresh(tmp_path, name="consistency.db"):
    db.close_current()
    db.init_db(tmp_path / name)
    return auth.ensure_schema()


def test_global_progress_all_courses_and_matches_account_and_report(tmp_path):
    _fresh(tmp_path, "global.db")
    from app.engines import progress as P  # noqa: PLC0415

    a1 = AccountRepo.upsert(uid="u1", phone="1", extra={"name": "示例同学C"})
    a2 = AccountRepo.upsert(uid="u2", phone="2", extra={"name": "示例同学B"})
    h = CourseRepo.upsert(a1, "h", "ch", "历史完成课")
    CourseRepo.set_counts(h, 93, 93, "finished")
    c1 = CourseRepo.upsert(a1, "c1", "cc1", "进行中1")
    CourseRepo.set_counts(c1, 23, 10, "running")
    c2 = CourseRepo.upsert(a1, "c2", "cc2", "已被取消勾选的课")
    CourseRepo.set_counts(c2, 23, 5, "running")
    CourseRepo.set_enabled(c2, False)                     # 不参与刷课，但仍属于总课程 / 学生查课页可见
    c3 = CourseRepo.upsert(a2, "c3", "cc3", "另一账号进行中")
    CourseRepo.set_counts(c3, 100, 20, "running")
    CourseRepo.upsert(a2, "c4", "cc4", "未同步课")          # 0/0 不计入分母

    g = P.global_progress()
    assert g == {"courses": 5, "total": 239, "done": 128, "percent": 53.6}
    report = P.progress_report(a1)
    assert report["global"] == g, "顶部总学习进度（progress_report）必须与全局函数完全一致"
    ap1, ap2 = P.account_progress(a1), P.account_progress(a2)
    assert (ap1["done"], ap1["total"]) == (108, 139)
    assert (ap2["done"], ap2["total"]) == (20, 100)
    # 各账号进度之和 == 总进度（同一批课程、同一口径）
    assert ap1["done"] + ap2["done"] == g["done"] and ap1["total"] + ap2["total"] == g["total"]
    # done 大于 total 的矛盾计数被钳制，不虚增完成数
    c3row = CourseRepo.get(c3)
    CourseRepo.set_counts(c3, 30, 40, "running")           # 服务端偶发 40/30
    g2 = P.global_progress()
    assert g2["done"] == 93 + 10 + 5 + 30 and g2["total"] == 93 + 23 + 23 + 30
    assert P.progress_report()["global"] == g2
    assert P.account_progress(a2)["done"] == 30
    db.close_current()


def test_progress_and_logs_consistent_across_monitor_web_and_admin(tmp_path):
    from app.server import http_server  # noqa: PLC0415

    initial = _fresh(tmp_path, "surfaces.db")
    assert auth.change_own_password(1, initial, ADMIN_PW)["ok"]
    from PySide6.QtWidgets import QApplication  # noqa: PLC0415

    app = QApplication.instance() or QApplication([])
    a1 = AccountRepo.upsert(uid="u-yi", phone="1", extra={"name": "示例同学C", "uname": "2025000003"})
    a2 = AccountRepo.upsert(uid="u-li", phone="2", extra={"name": "示例同学B", "uname": "2025000002"})
    AccountRepo.set_remark(a1, "示例同学C")
    AccountRepo.set_remark(a2, "示例同学B")
    h = CourseRepo.upsert(a1, "h", "ch", "已完成历史课")
    CourseRepo.set_counts(h, 93, 93, "finished")
    c1 = CourseRepo.upsert(a1, "c1", "cc1", "进行中1")
    CourseRepo.set_counts(c1, 23, 10, "running")
    c2 = CourseRepo.upsert(a2, "c2", "cc2", "另一账号进行中")
    CourseRepo.set_counts(c2, 100, 20, "running")
    c3 = CourseRepo.upsert(a2, "c3", "cc3", "取消勾选的课")
    CourseRepo.set_counts(c3, 23, 5, "running")
    CourseRepo.set_enabled(c3, False)
    from app.engines.progress import global_progress  # noqa: PLC0415

    g = global_progress()
    assert (g["courses"], g["done"], g["total"], g["percent"]) == (4, 128, 239, 53.6)

    # 1) 桌面运行监控「全局」= 规范口径（不再只看监控队列里的课程）
    from app.ui.pages.monitor_page import MonitorPage  # noqa: PLC0415

    page = MonitorPage()
    try:
        page._refresh_global({"only": {"course_ref": c1}})
        assert page.global_text.text() == "全局 54%  128 / 239"
        assert page.global_bar.value() == 53
    finally:
        page.close()

    # 2) 网页端点：学生 /api/summary、后台概览 study_*、后台日志带账号名
    http_server.start("127.0.0.1", 0, token="T", admin_port=0)
    sbase = f"http://127.0.0.1:{http_server.get_port()}"
    abase = f"http://127.0.0.1:{http_server.get_admin_port()}"
    try:
        with urllib.request.urlopen(sbase + "/api/summary", timeout=5) as r:
            summ = json.loads(r.read().decode("utf-8"))
        assert (summ["courses"], summ["done"], summ["total"], summ["percent"]) == (4, 128, 239, 53.6)

        jar = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        jar.open(abase + "/admin?token=T", timeout=5).read()
        req = urllib.request.Request(abase + "/api/admin/login", data=json.dumps({"username": "admin", "password": ADMIN_PW}).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with jar.open(req, timeout=10) as r:
            assert json.loads(r.read().decode("utf-8"))["ok"]
        with jar.open(abase + "/api/admin/overview", timeout=10) as r:
            ov = json.loads(r.read().decode("utf-8"))
        assert (ov["study_courses"], ov["study_done"], ov["study_total"], ov["study_percent"]) == (4, 128, 239, 53.6)
        assert ov["courses"] == 4

        # 3) 日志：每条带解析后的账号名；按账号筛选只返回该账号的日志（含刚写入的两人的日志）
        LogRepo.add("INFO", "study", "示例同学C：文档接口已响应", a1)
        LogRepo.add("INFO", "study", "示例同学C：任务点完成", a1)
        LogRepo.add("INFO", "study", "示例同学B：视频播放中", a2)
        LogRepo.add("INFO", "cdp", "视频时长 7099s", a2)
        LogRepo.add("INFO", "system", "未关联账号的系统日志")
        with jar.open(abase + "/api/admin/logs?limit=50", timeout=10) as r:
            data = json.loads(r.read().decode("utf-8"))
        by_msg = {row["message"]: row for row in data["logs"]}
        assert by_msg["示例同学C：文档接口已响应"]["account_name"] == "示例同学C"
        assert by_msg["示例同学B：视频播放中"]["account_name"] == "示例同学B"
        assert by_msg["未关联账号的系统日志"]["account_name"] == ""
        acc_names = {a["id"]: a["name"] for a in data["accounts"]}
        assert acc_names[a1] == "示例同学C" and acc_names[a2] == "示例同学B"
        with jar.open(abase + f"/api/admin/logs?limit=50&account_id={a2}", timeout=10) as r:
            only = json.loads(r.read().decode("utf-8"))
        msgs = [row["message"] for row in only["logs"]]
        assert "示例同学B：视频播放中" in msgs and "视频时长 7099s" in msgs
        assert all(row["account_id"] == a2 and row["account_name"] == "示例同学B" for row in only["logs"])
        assert "示例同学C：任务点完成" not in msgs
    finally:
        http_server.stop_current()
        db.close_current()
