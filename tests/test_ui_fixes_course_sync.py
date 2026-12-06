# -*- coding: utf-8 -*-
"""UI 修复回归：课程页「同步选中课程」的账号快照与回调守卫。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core import db  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo  # noqa: E402


def _qapp():
    app = QApplication.instance() or QApplication([])
    del app


class FakeMessageBox:
    infos: list = []
    warnings: list = []

    @classmethod
    def information(cls, _parent, title, text, *args, **kwargs):
        cls.infos.append((title, text))

    @classmethod
    def warning(cls, _parent, title, text, *args, **kwargs):
        cls.warnings.append((title, text))


def _setup_page(tmp_path, monkeypatch):
    """建 A/B 两个账号各一门课，返回 (page, aid_a, aid_b, captured, seen)。"""
    db.close_current()
    db.init_db(tmp_path / "ui_fix_sync.db")
    aid_a = AccountRepo.upsert("100000001", cookies={})
    aid_b = AccountRepo.upsert("100000002", cookies={})
    CourseRepo.upsert(aid_a, "c1", "cl1", "课程A")
    CourseRepo.upsert(aid_b, "c2", "cl2", "课程B")

    _qapp()
    from app.ui.pages import course_page as module  # noqa: PLC0415

    class FakeSession:
        pass

    class FakeSync:
        def __init__(self, _session):
            pass

        def sync_course_detail(self, _ref):
            return {"ok": True, "tasks": 1}

    seen_accounts: list = []
    captured: dict = {}

    def fake_get(account_id):
        seen_accounts.append(account_id)
        return FakeSession()

    def fake_async(fn, on_done=None, on_error=None, *args, **kwargs):
        # 不立刻执行：模拟「同步进行中用户切账号」
        captured["fn"] = fn
        captured["on_done"] = on_done
        captured["on_error"] = on_error
        return None

    monkeypatch.setattr(module.account_manager, "get", fake_get)
    monkeypatch.setattr(module, "CourseSync", FakeSync)
    monkeypatch.setattr(module, "run_async", fake_async)
    monkeypatch.setattr(module, "QMessageBox", FakeMessageBox)

    page = module.CoursePage()
    page.set_account(aid_a)
    # 勾选账号 A 的课程，避开「同步全部」的确认弹窗
    item = page.tree.topLevelItem(0)
    item.setCheckState(0, Qt.Checked)
    return page, aid_a, aid_b, captured, seen_accounts


def test_sync_selected_snapshots_account_id(tmp_path, monkeypatch):
    """_sync_selected 的后台闭包用点击时的账号快照，同步中切账号不串号。"""
    page, aid_a, aid_b, captured, seen_accounts = _setup_page(tmp_path, monkeypatch)

    page._sync_selected()
    assert page.account_id == aid_a

    # 同步进行中切到账号 B
    page.set_account(aid_b)

    # 后台任务此刻才真正执行：必须用点击时快照的 A 会话
    results = captured["fn"]()
    assert seen_accounts == [aid_a]
    assert results and results[0][1] == {"ok": True, "tasks": 1}
    page.close()
    db.close_current()


def test_sync_selected_stale_callback_skips_ui_refresh(tmp_path, monkeypatch):
    """回调触达时账号已变：跳过标题/弹窗刷新，不能把旧账号结果糊到新账号上。"""
    page, aid_a, aid_b, captured, _seen = _setup_page(tmp_path, monkeypatch)

    page._sync_selected()
    page.set_account(aid_b)
    results = captured["fn"]()
    FakeMessageBox.infos = []
    FakeMessageBox.warnings = []

    captured["on_done"](results)   # 期间用户已切到 B

    assert page.account_id == aid_b
    assert "同步完成" not in page.title.text()
    assert FakeMessageBox.infos == [] and FakeMessageBox.warnings == []
    assert page.btn_sync.isEnabled()   # 按钮状态照常恢复

    # 回到 A 后的正常路径不受影响：账号一致时才出「同步完成」
    FakeMessageBox.infos = []
    page.set_account(aid_a)
    page._sync_selected()
    results = captured["fn"]()
    captured["on_done"](results)
    assert "同步完成" in page.title.text()
    assert FakeMessageBox.infos and "同步完成" in FakeMessageBox.infos[0][0]
    page.close()
    db.close_current()


def test_sync_button_enabled_when_courses_loaded(tmp_path, monkeypatch):
    """有课程时「同步选中课程」应可点击——否则初始 setEnabled(False) 后一直灰。"""
    page, _a, _b, _c, _s = _setup_page(tmp_path, monkeypatch)
    assert page._courses, "setup 应加载到课程"
    assert page.btn_sync.isEnabled(), "有课程时同步按钮应启用（之前漏启用导致无法点击）"
    page.close()
    db.close_current()
