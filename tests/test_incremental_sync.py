# -*- coding: utf-8 -*-
"""增量同步：已成功抓取的章节二次同步跳过，force=True 才全量刷新。"""

from app.core import db
from app.core.repo import AccountRepo, CourseRepo, TaskRepo
from app.engines.course import CourseSync


class _Api:
    last_chapter_debug = {}

    def get_chapter_tree(self, *_a, **_k):
        return [
            {"chapter_id": "ch1", "knowledge_id": "k1", "name": "第一章", "idx": 0},
            {"chapter_id": "ch2", "knowledge_id": "k2", "name": "第二章", "idx": 1},
        ]

    def get_server_progress(self, *_a, **_k):
        return {"ok": False}


class _Session:
    account_id = 1

    def __init__(self):
        self.api = _Api()


def test_incremental_sync_skips_cached_chapters_unless_forced(tmp_path, monkeypatch):
    db.close_current()
    db.init_db(tmp_path / "inc_sync.db")
    aid = AccountRepo.upsert(uid="u1", state="online")
    cref = CourseRepo.upsert(aid, "c1", "cl1", "课程")
    sync = CourseSync(_Session())
    sync.incremental_sync = True
    calls = []

    def fake_fetch(_course, ch):
        calls.append(ch["chapter_id"])
        return {"ok": True, "tasks": [{"task_key": f"t{ch['chapter_id']}", "task_type": "video",
                                       "title": "视频", "knowledge_id": ch["knowledge_id"]}],
                "truncated": False}

    monkeypatch.setattr(sync, "_fetch_tasks", fake_fetch)
    first = sync.sync_course_detail(cref)
    assert first["ok"] and len(calls) == 2
    calls.clear()
    second = sync.sync_course_detail(cref)
    assert second["ok"] and calls == []          # 二次同步全部走缓存
    assert len(TaskRepo.list_for_course(cref)) == 2
    forced = sync.sync_course_detail(cref, force=True)
    assert forced["ok"] and sorted(calls) == ["ch1", "ch2"]
    db.close_current()


def test_incremental_sync_retries_chapter_when_task_persistence_fails(tmp_path, monkeypatch):
    """章节任务点未成功落库时不能写入增量缓存，否则下次同步会永久跳过。"""
    db.close_current()
    db.init_db(tmp_path / "inc_sync_write_fail.db")
    aid = AccountRepo.upsert(uid="u1", state="online")
    cref = CourseRepo.upsert(aid, "c1", "cl1", "课程")
    sync = CourseSync(_Session())
    sync.incremental_sync = True
    calls = []

    monkeypatch.setattr(
        sync.api,
        "get_chapter_tree",
        lambda *_a, **_k: [
            {"chapter_id": "ch1", "knowledge_id": "k1", "name": "第一章", "idx": 0}
        ],
    )

    def fake_fetch(_course, ch):
        calls.append(ch["chapter_id"])
        return {
            "ok": True,
            "tasks": [
                {
                    "task_key": "t-ch1",
                    "task_type": "video",
                    "title": "视频",
                    "knowledge_id": ch["knowledge_id"],
                }
            ],
            "truncated": False,
        }

    monkeypatch.setattr(sync, "_fetch_tasks", fake_fetch)
    real_upsert = TaskRepo.upsert
    attempts = {"n": 0}

    def flaky_upsert(*args, **kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("database temporarily unavailable")
        return real_upsert(*args, **kwargs)

    monkeypatch.setattr(TaskRepo, "upsert", staticmethod(flaky_upsert))
    sync.sync_course_detail(cref)
    second = sync.sync_course_detail(cref)

    assert calls == ["ch1", "ch1"]
    assert second["ok"] is True
    assert len(TaskRepo.list_for_course(cref)) == 1
    db.close_current()
