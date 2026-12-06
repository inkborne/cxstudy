# -*- coding: utf-8 -*-
"""多账号运行监控回归测试。

问题背景（用户实测反馈）：
1. 多账号时多个任务抢同一个实时横幅（current_task）；
2. 多账号日志混在一个窗口互相覆盖；
3. 没有删除已停止任务行的按钮（应放在错误列旁）；
4. 点击账号/行应只显示那个账号的日志；
5. 全局进度不对——它应只统计「运行监控里那些科目」，不含早已刷完、
   不在监控里的课程（否则被历史完成课拉高）。
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core import db  # noqa: E402

_app = None


def _qapp():
    global _app
    _app = QApplication.instance() or QApplication([])
    return _app


@pytest.fixture()
def tmpdb(tmp_path):
    db.close_current()
    db.init_db(tmp_path / "monitor.db")
    from app.core.repo import AccountRepo
    aid = AccountRepo.upsert("u1", cookies={})
    yield {"aid": aid}
    db.close_current()


def _mk_unit(uid, account_id, course_ref, label, state="running"):
    return {
        "unit_id": uid, "account_id": account_id, "course_ref": course_ref,
        "label": label, "state": state,
        "stat": {"course_ref": course_ref, "name": label, "total": 10,
                 "done": 3, "skipped": 0},
        "elapsed": 5.0, "estimated_total": None, "remaining": None,
        "estimated_finish_at": None, "error": "",
    }


def _mk_page():
    from app.ui.pages.monitor_page import MonitorPage
    return MonitorPage()


def test_global_only_counts_monitor_courses(tmpdb):
    """全局只统计运行监控里的科目，不含不在监控里的历史完成课。"""
    _qapp()
    from app.core.repo import CourseRepo

    # 账号1 的「毛泽东」早已刷完（不在监控）；账号2/3 的「形势」在监控
    hi = CourseRepo.upsert(tmpdb["aid"], "c_hi", "cl_hi", "毛泽东")
    CourseRepo.set_counts(hi, 93, 93)          # 历史完成课，93/93
    a = CourseRepo.upsert(tmpdb["aid"], "c_a", "cl_a", "形势A")
    CourseRepo.set_counts(a, 23, 10)
    b = CourseRepo.upsert(tmpdb["aid"], "c_b", "cl_b", "形势B")
    CourseRepo.set_counts(b, 23, 5)

    page = _mk_page()
    # 监控里只有 a、b 两门（没有毛泽东）
    want = {
        "u1": _mk_unit("u1", tmpdb["aid"], a, "形势A"),
        "u2": _mk_unit("u2", tmpdb["aid"], b, "形势B"),
    }
    page._refresh_global(want)
    # 应为 (10+5) / (23+23) = 15/46，而非把毛泽东 93 加进来
    assert page.global_text.text() == "全局 33%  15 / 46"
    page.close()
    db.close_current()


def test_global_counts_each_course_once(tmpdb):
    """同一门课多个单元（运行+已停止）只算一次。"""
    _qapp()
    from app.core.repo import CourseRepo

    ref = CourseRepo.upsert(tmpdb["aid"], "c1", "cl1", "形势")
    CourseRepo.set_counts(ref, 23, 23)
    page = _mk_page()
    want = {
        "u1": _mk_unit("u1", tmpdb["aid"], ref, "形势", state="running"),
        "u2": _mk_unit("u2", tmpdb["aid"], ref, "形势", state="finished"),
    }
    page._refresh_global(want)
    assert page.global_text.text() == "全局 100%  23 / 23", "同一 course_ref 被重复累加"
    page.close()
    db.close_current()


def test_banner_and_log_scoped_to_account(tmpdb):
    """聚焦账号时，实时横幅/日志只显示该账号，多账号不互相抢。"""
    _qapp()
    page = _mk_page()
    page._log_account = 2   # 聚焦账号2

    from app.core.bus import EV_TASK
    # 账号1 和账号2 各发一条 playing（旧 bug：两者都覆盖横幅）
    page._on_task({"account_id": 1, "state": "playing", "title": "A课",
                   "chapter": "第1章", "current_time": 5, "duration": 60,
                   "media_count": 1})
    page._on_task({"account_id": 2, "state": "playing", "title": "B课",
                   "chapter": "第2章", "current_time": 9, "duration": 60,
                   "media_count": 1})
    # 横幅应停在账号2 的 B课（不被账号1 抢），且含账号2 的章节
    assert "B课" in page.current_task.text()
    assert "第2章" in page.current_task.text()

    # 日志：账号1 的日志被过滤掉，账号2 的保留
    page._on_log({"level": "INFO", "module": "m", "message": "账号1日志",
                  "account_id": 1})
    page._on_log({"level": "INFO", "module": "m", "message": "账号2日志",
                  "account_id": 2})
    txt = page.log_view.toPlainText()
    assert "账号2日志" in txt
    assert "账号1日志" not in txt
    page.close()
    db.close_current()


def test_click_row_focuses_account(tmpdb):
    """点击任务行 → 账号下拉切到该账号（点账号看该账号日志）。"""
    _qapp()
    page = _mk_page()
    page.account_box.addItem("账号X", 77)
    page._unit_account["uid9"] = 77
    # 塞一行并选中
    page.table.setRowCount(1)
    from PySide6.QtWidgets import QTableWidgetItem
    page.table.setItem(0, 7, QTableWidgetItem("uid9"))  # unit_id 列（去掉预计总耗时后在第 7 列）
    page.table.selectRow(0)
    page._on_row_selected()
    assert page._log_account == 77
    page.close()
    db.close_current()


def test_dismiss_removes_row(tmpdb):
    """移除按钮把行从监控里去掉，且不再回表。"""
    _qapp()
    page = _mk_page()
    want = {"u1": _mk_unit("u1", 1, 10, "形势", state="finished")}
    # 造一行
    page.table.setRowCount(1)
    page._fill_row(0, want["u1"])
    page._rows = {"u1": 0}
    page._dismiss("u1")
    assert page.table.rowCount() == 0
    assert "u1" in page._dismissed
    # 再来一个同 uid 的快照，也不该进表（在 _on_queue 里被过滤）
    page.close()
    db.close_current()
