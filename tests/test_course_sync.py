# -*- coding: utf-8 -*-
"""课程同步：重复同步会刷新章节，而不是永久跳过整章。"""

from app.core import db
from app.core.repo import AccountRepo, CourseRepo, TaskRepo
from app.engines.course import CourseSync


class FakeSession:
    account_id = 1

    def __init__(self):
        self.api = FakeAPI()


class FakeAPI:
    def __init__(self):
        self.tasks = [{"task_key": "a", "task_type": "video", "title": "A"}]

    def get_chapter_tree(self, *_args, **_kwargs):
        return [{"chapter_id": "ch1", "knowledge_id": "k1", "name": "第一章", "idx": 0}]

    def get_server_progress(self, *_args, **_kwargs):
        return {"ok": False}


def test_refresh_discovers_new_task_in_existing_chapter(tmp_path, monkeypatch):
    db.close_current()
    db.init_db(tmp_path / "sync.db")
    aid = AccountRepo.upsert("u1", cookies={})
    cref = CourseRepo.upsert(aid, "c1", "cl1", "课程")
    sync = CourseSync(FakeSession())
    # _fetch_tasks 新契约：返回 {ok, tasks, truncated}（truncated=True 禁止删旧任务）
    monkeypatch.setattr(
        sync, "_fetch_tasks",
        lambda _course, _chapter: {"ok": True, "tasks": list(sync.api.tasks),
                                   "truncated": False})

    first = sync.sync_course_detail(cref)
    assert first["tasks"] == 1
    assert len(TaskRepo.list_for_course(cref)) == 1

    sync.api.tasks.append({"task_key": "b", "task_type": "document", "title": "B"})
    second = sync.sync_course_detail(cref)
    assert second["tasks"] == 2
    assert {t["task_key"] for t in TaskRepo.list_for_course(cref)} == {"a", "b"}
    db.close_current()


def test_sync_prunes_deleted_tasks_only_when_complete(tmp_path, monkeypatch):
    """服务端删掉的附件要清掉；抓取截断时绝不能删（部分结果≠全量）。"""
    db.close_current()
    db.init_db(tmp_path / "sync2.db")
    aid = AccountRepo.upsert("u2", cookies={})
    cref = CourseRepo.upsert(aid, "c2", "cl2", "课程")
    sync = CourseSync(FakeSession())
    fetch_state = {"ok": True,
                   "tasks": [{"task_key": "a", "task_type": "video", "title": "A"},
                             {"task_key": "b", "task_type": "document", "title": "B"}],
                   "truncated": False}
    monkeypatch.setattr(
        sync, "_fetch_tasks",
        lambda _course, _chapter: dict(fetch_state))
    sync.sync_course_detail(cref)
    assert len(TaskRepo.list_for_course(cref)) == 2

    # 教师删了 b：完整抓取时 b 被清理
    fetch_state["tasks"] = [{"task_key": "a", "task_type": "video", "title": "A"}]
    sync.sync_course_detail(cref)
    assert {t["task_key"] for t in TaskRepo.list_for_course(cref)} == {"a"}

    # 截断结果：即使只剩 a，也不能删别的任务
    fetch_state["tasks"] = []
    fetch_state["truncated"] = True
    sync.sync_course_detail(cref)
    assert {t["task_key"] for t in TaskRepo.list_for_course(cref)} == {"a"}
    db.close_current()
