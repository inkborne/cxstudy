# -*- coding: utf-8 -*-
"""课程同步：不能把「已结束/未开始」的课程在导入阶段丢掉。"""

from __future__ import annotations

from app.core import db
from app.core.repo import AccountRepo, CourseRepo


class _Api:
    def __init__(self, courses):
        self._courses = courses

    def get_course_list(self):
        return list(self._courses)


class _Session:
    def __init__(self, courses):
        self.account_id = 1
        self.api = _Api(courses)


def _session_for(aid: int) -> _Session:
    return _Session.__new__(_Session)


def test_sync_courses_imports_finished_and_not_started(tmp_path):
    """服务端 3 门（running/finished/not_started）→ 本地必须 3 门全入库。

    历史 bug：`sync.filter_finished` 被当成**导入**过滤，`continue` 掉已结束/未开始，
    服务端 25 门只剩 10 门进库，用户看到「部分课程同步不上」。
    """
    from app.engines.course import CourseSync

    db.close_current()
    db.init_db(tmp_path / "sync_all.db")
    aid = AccountRepo.upsert(uid="u_sync", phone="u_sync", extra={"name": "同步测试"})

    raw = [
        {"course_id": "c1", "clazz_id": "l1", "name": "进行中的课", "status": "running"},
        {"course_id": "c2", "clazz_id": "l2", "name": "已结束的课", "status": "finished"},
        {"course_id": "c3", "clazz_id": "l3", "name": "未开始的课", "status": "not_started"},
    ]
    sess = _session_for(aid)
    sess.account_id = aid
    sess.api = _Api(raw)

    out = CourseSync(sess).sync_courses()

    assert len(out) == 3                     # 一门都不能丢
    names = {c["name"] for c in CourseRepo.list_for_account(aid)}
    assert names == {"进行中的课", "已结束的课", "未开始的课"}
    db.close_current()


def test_course_page_has_select_all_tristate_sync():
    """表头「全选」必须按子项真实状态回写（否则新账号全勾但表头不勾）。"""
    import inspect

    from app.ui.pages import course_page

    src = inspect.getsource(course_page.CoursePage)
    assert "def _sync_select_all" in src
    assert "PartiallyChecked" in src
    # 渲染完成后与单项变更后都要刷新
    assert src.count("self._sync_select_all()") >= 2
