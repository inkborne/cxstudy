# -*- coding: utf-8 -*-
"""UI 宽度稳定性回归：同步课程时动态文本不能牵动布局/窗口宽度。

问题背景：课程页顶部标题（课程统计 / 同步进度）、监控页当前任务横幅、
状态栏等控件都是动态文本 QLabel。QLabel 的 minimumSizeHint 随文本长度
增长，布局最小宽度被顶大 → 同步过程中窗口宽度被反复推挤。树/表格的
ResizeToContents 列也会随内容每帧重算列宽。

修复策略：
- 固定宽度 + 省略号（课程页标题、监控页全局文本、题库计数）；
- QSizePolicy.Ignored + minimumWidth(0)（横幅/状态栏类全宽标签）；
- 表格/树列改 QHeaderView.Fixed。
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QHeaderView  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402

from app.core import db  # noqa: E402

_app = None


def _qapp():
    global _app
    _app = QApplication.instance() or QApplication([])
    return _app


LONG = "正在同步《可编程控制器应用技术》第 12/24 章（50%）· 3.2 复杂电路的分析方法与案例分析"
SHORT = "课程"


def test_course_title_does_not_grow_layout(tmp_path):
    _qapp()
    db.close_current()
    db.init_db(tmp_path / "ui.db")
    from app.ui.pages.course_page import CoursePage  # noqa: PLC0415

    page = CoursePage()
    page.show()
    _app.processEvents()
    base = page.minimumSizeHint().width()
    for text in (LONG, SHORT, LONG + LONG, "课程（34 门 / 20/340 任务点）"):
        page._set_title(text)
        _app.processEvents()
        assert page.minimumSizeHint().width() == base, (
            f"标题文本改变了页面布局最小宽度：{text[:20]!r}")
    page.close()
    db.close_current()


def test_course_title_elides_long_text(tmp_path):
    _qapp()
    db.close_current()
    db.init_db(tmp_path / "ui2.db")
    from app.ui.pages.course_page import CoursePage, TITLE_WIDTH  # noqa: PLC0415

    page = CoursePage()
    page._set_title(LONG * 2)   # 字号收敛到 12px 后单倍 LONG 已放得下，用两倍确保超宽
    assert page.title.text() != LONG * 2
    assert page.title.text().endswith("…")
    assert page.title.width() <= TITLE_WIDTH
    # 完整文本仍可追加（append 基于 _title_full 而不是截断文本）
    page._set_title("· 已刷新 3 门课程", append=True)
    assert "可编程控制器应用技术" in page._title_full
    page.close()
    db.close_current()


def test_course_title_sync_progress_not_clobbered_by_refresh(tmp_path):
    """同步期间 refresh() 不得覆盖进度标题/重启用按钮。"""
    _qapp()
    db.close_current()
    db.init_db(tmp_path / "ui3.db")
    from app.ui.pages.course_page import CoursePage  # noqa: PLC0415

    page = CoursePage()
    page._syncing = True
    page._set_title("正在同步《X》第 1/2 章（50%）· 第一章")
    before = page._title_full
    page.btn_start.setEnabled(False)
    page.refresh()
    assert page._title_full == before, "refresh() 在同步期间覆盖了进度标题"
    assert not page.btn_start.isEnabled(), "refresh() 在同步期间重新启用了按钮"
    page._syncing = False
    page.close()
    db.close_current()


def test_tree_and_table_columns_use_fixed_width(tmp_path):
    _qapp()
    db.close_current()
    db.init_db(tmp_path / "ui4.db")
    from app.ui.pages.course_page import CoursePage  # noqa: PLC0415
    from app.ui.pages.monitor_page import MonitorPage  # noqa: PLC0415
    from app.ui.pages.account_page import AccountPage  # noqa: PLC0415

    for factory, header_attr, is_tree in (
        (lambda: CoursePage(), "tree", True),
        (lambda: MonitorPage(), "table", False),
        (lambda: AccountPage(profiles=None), "table", False),
    ):
        page = factory()
        widget = getattr(page, header_attr)
        header = widget.header() if is_tree else widget.horizontalHeader()
        # ResizeToContents 会随内容每帧重算列宽（宽度抖动源）；
        # Fixed/Stretch/Interactive 都是稳定宽度。
        count = header.count()
        for i in range(count):
            mode = header.sectionResizeMode(i)
            assert mode != QHeaderView.ResizeToContents, (
                f"{type(page).__name__} 第 {i} 列是 ResizeToContents，会随内容重算列宽")
        page.close()
    db.close_current()


def test_dynamic_banners_do_not_grow_layout(tmp_path):
    _qapp()
    db.close_current()
    db.init_db(tmp_path / "ui5.db")
    from app.ui.pages.monitor_page import MonitorPage  # noqa: PLC0415

    page = MonitorPage()
    page.show()
    _app.processEvents()
    base = page.minimumSizeHint().width()
    page.current_task.setText("▶ 3.2 复杂电路的分析方法 · " + "很长的任务标题" * 10
                              + " — 12:34 / 56:78")
    _app.processEvents()
    assert page.minimumSizeHint().width() == base, "任务横幅文本撑宽了监控页布局"
    page.close()
    db.close_current()


def test_monitor_global_text_fixed_width(tmp_path):
    _qapp()
    db.close_current()
    db.init_db(tmp_path / "ui6.db")
    from app.ui.pages.monitor_page import MonitorPage  # noqa: PLC0415

    page = MonitorPage()
    assert page.global_text.minimumWidth() == page.global_text.maximumWidth()
    page.close()
    db.close_current()


def test_elapsed_shows_hms_not_seconds():
    """已耗时用 H:M:S（0:0:0）显示，不是裸秒数（640.4s）。"""
    from app.ui.pages.monitor_page import _hms  # noqa: PLC0415

    assert _hms(0) == "0:0:0"
    assert _hms(640.4) == "0:10:40"
    assert _hms(65) == "0:1:5"
    assert _hms(3661) == "1:1:1"
    assert _hms(None) == "0:0:0"


def test_status_and_summary_labels_ignored_policy(tmp_path):
    """状态栏/摘要类标签用 Ignored 策略，文本长度不影响布局最小宽度。"""
    _qapp()
    from PySide6.QtWidgets import QSizePolicy  # noqa: PLC0415

    from app.ui.pages.account_page import AccountPage  # noqa: PLC0415
    from app.ui.pages.history_page import HistoryPage  # noqa: PLC0415

    db.close_current()
    db.init_db(tmp_path / "ui7.db")
    page_a = AccountPage(profiles=None)
    page_h = HistoryPage()
    for label in (page_a.tip, page_h.summary):
        assert label.sizePolicy().horizontalPolicy() == QSizePolicy.Ignored
    page_a.close()
    page_h.close()
    db.close_current()
