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


def test_global_matches_canonical_all_courses(tmpdb):
    """运行监控「全局」= 全应用唯一口径：全部已同步课程（含不在监控队列里的历史完成课）。

    以前监控只统计当前队列里的课程，导致顶部「总学习进度」与监控「全局」对不上；
    现在两处都调用 engines.progress.global_progress()，数字与总任务点完全一致。
    """
    _qapp()
    from app.core.repo import CourseRepo
    from app.engines.progress import global_progress

    # 账号1 的「毛泽东」早已刷完（不在监控）；另外两门在监控
    hi = CourseRepo.upsert(tmpdb["aid"], "c_hi", "cl_hi", "毛泽东")
    CourseRepo.set_counts(hi, 93, 93)          # 历史完成课，93/93
    a = CourseRepo.upsert(tmpdb["aid"], "c_a", "cl_a", "形势A")
    CourseRepo.set_counts(a, 23, 10)
    b = CourseRepo.upsert(tmpdb["aid"], "c_b", "cl_b", "形势B")
    CourseRepo.set_counts(b, 23, 5)

    page = _mk_page()
    # 监控里只有 a、b 两门（没有毛泽东）；全局仍按全部课程统计
    want = {
        "u1": _mk_unit("u1", tmpdb["aid"], a, "形势A"),
        "u2": _mk_unit("u2", tmpdb["aid"], b, "形势B"),
    }
    page._refresh_global(want)
    g = global_progress()
    assert (g["done"], g["total"], g["courses"]) == (108, 139, 3)
    assert g["percent"] == 77.7
    assert page.global_text.text() == "全局 78%  108 / 139"
    assert page.global_bar.value() == 77
    # 不传 want / 传空 dict 也得到同一组数字（不再依赖监控队列）
    page._refresh_global({})
    assert page.global_text.text() == "全局 78%  108 / 139"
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


def test_log_account_filter_lists_new_accounts_and_renames(tmpdb):
    """日志筛选下拉必须包含所有账号（含 MonitorPage 创建之后新增的），并显示正确姓名。"""
    _qapp()
    from app.core.repo import AccountRepo

    page = _mk_page()
    # 初始：只有临时库 fixture 的一个账号
    initial_ids = [page.account_box.itemData(i) for i in range(page.account_box.count())]
    assert initial_ids == [None, tmpdb["aid"]]
    # 运行中新增两个账号（模拟扫码/密码添加）
    a2 = AccountRepo.upsert(uid="u2", cookies={}, extra={"name": "示例同学B", "uname": "2025000002"})
    a3 = AccountRepo.upsert(uid="u3", cookies={}, extra={"name": "示例同学C", "uname": "2025000003"})
    page.refresh_accounts()
    ids = [page.account_box.itemData(i) for i in range(page.account_box.count())]
    names = [page.account_box.itemText(i) for i in range(page.account_box.count())]
    assert ids == [None, tmpdb["aid"], a2, a3]
    assert "示例同学B" in names and "示例同学C" in names
    # 选中「示例同学B」：只显示她的日志，并带上名字前缀
    page.account_box.setCurrentIndex(ids.index(a2))
    assert page._log_account == a2
    page._on_log({"level": "INFO", "module": "study", "message": "示例同学B的日志", "account_id": a2})
    page._on_log({"level": "INFO", "module": "study", "message": "示例同学C的日志", "account_id": a3})
    txt = page.log_view.toPlainText()
    assert "[示例同学B] 示例同学B的日志" in txt and "示例同学C的日志" not in txt
    # 改名后下拉文字同步更新（备注优先，与主窗口左侧账号列表一致）
    AccountRepo.set_remark(a3, "示例同学C（改名）")
    page.refresh_accounts()
    names = [page.account_box.itemText(i) for i in range(page.account_box.count())]
    assert "示例同学C（改名）" in names
    # 删除当前聚焦的账号 → 下拉移除该项并回落到「全部账号」
    AccountRepo.delete(a2)
    page.refresh_accounts()
    ids = [page.account_box.itemData(i) for i in range(page.account_box.count())]
    assert a2 not in ids and page._log_account is None
    assert "示例同学B的日志" in page.log_view.toPlainText()     # 回落全部后重渲染能看到所有账号日志
    page.close()
    db.close_current()


def test_log_view_preloads_recent_history_with_account_names(tmpdb):
    """重新打开程序/监控页时载入最近历史日志（带账号名），不会只有空白或只有部分人的日志。"""
    _qapp()
    from app.core.repo import AccountRepo, LogRepo

    a2 = AccountRepo.upsert(uid="u2", cookies={}, extra={"name": "示例同学B"})
    a3 = AccountRepo.upsert(uid="u3", cookies={}, extra={"name": "示例同学C"})
    LogRepo.add("INFO", "study", "示例同学B：任务点完成 A", a2)
    LogRepo.add("INFO", "study", "示例同学C：任务点完成 B", a3)
    LogRepo.add("WARN", "study", "示例同学C：章节还差 5 个任务点", a3)
    LogRepo.add("INFO", "cdp", "无账号归属的系统日志")
    page = _mk_page()
    txt = page.log_view.toPlainText()
    assert "[示例同学B] 李诗雨" not in txt
    assert "[示例同学B] 示例同学B：任务点完成 A" in txt
    assert "[示例同学C] 示例同学C：任务点完成 B" in txt
    assert "[示例同学C] 示例同学C：章节还差 5 个任务点" in txt
    assert "无账号归属的系统日志" in txt
    # 历史日志进入缓冲区后，切换账号筛选也能过滤到「示例同学C」的两条
    idx = page.account_box.findData(a3)
    assert idx >= 0
    page.account_box.setCurrentIndex(idx)
    txt = page.log_view.toPlainText()
    assert "示例同学C：任务点完成 B" in txt and "示例同学C：章节还差 5 个任务点" in txt
    assert "示例同学B：任务点完成 A" not in txt
    page.close()
    db.close_current()
