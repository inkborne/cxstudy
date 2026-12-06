# -*- coding: utf-8 -*-
"""课程页“刷新列表”的可见反馈回归。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core import db  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo  # noqa: E402


def test_refresh_list_runs_remote_sync_and_shows_result(tmp_path, monkeypatch):
    db.close_current()
    db.init_db(tmp_path / "course_refresh.db")
    aid = AccountRepo.upsert("100000001", cookies={})
    CourseRepo.upsert(aid, "c1", "cl1", "测试课程")

    app = QApplication.instance() or QApplication([])
    del app

    from app.ui.pages import course_page as module

    class FakeSession:
        pass

    class FakeSync:
        def __init__(self, _session):
            pass

        def sync_courses(self):
            return [{"course_ref": 1, "name": "测试课程"}]

    page = None
    busy_text = []

    def fake_async(fn, on_done=None, on_error=None, *args, **kwargs):
        busy_text.append(page.btn_refresh.text())
        try:
            result = fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            if on_error:
                on_error(str(exc))
            return None
        if on_done:
            on_done(result)
        return None

    monkeypatch.setattr(module.account_manager, "get", lambda _aid: FakeSession())
    monkeypatch.setattr(module, "CourseSync", FakeSync)
    monkeypatch.setattr(module, "run_async", fake_async)

    page = module.CoursePage()
    page.set_account(aid)
    assert page.btn_refresh.text() == "刷新列表"

    page._refresh_courses()

    assert busy_text == ["刷新中…"]
    assert page.btn_refresh.isEnabled()
    assert page.btn_refresh.text() == "刷新列表"
    assert "已刷新 1 门课程" in page.title.text()
    page.close()
    db.close_current()
