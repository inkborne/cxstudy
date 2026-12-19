# -*- coding: utf-8 -*-
"""回归覆盖本轮审查修复：配置快照、独立会话、Cookie 清理、空结果清理。"""

from __future__ import annotations

from app.core import db
from app.core.http import HttpClient
from app.core.repo import AccountRepo, ChapterRepo, CourseRepo, TaskRepo
from app.engines.account import AccountManager
from app.engines.answer import answer_source_order


def test_answer_source_order_honors_explicit_mode_with_switches():
    order = answer_source_order({
        "answer.mode": "ai,local,online,daxue",
        "answer.use_local": "1",
        "answer.use_online": "1",
        "answer.use_daxuesoutijiang": "1",
        "answer.use_ai": "1",
    })
    assert order == ["ai", "local", "online", "daxue"]


def test_http_set_cookies_can_clear_stale_values():
    client = HttpClient(cookies={"old": "1", "keep": "2"})
    client.set_cookies({"keep": "3", "new": "4"}, clear=True)
    assert client.cookies_dict() == {"keep": "3", "new": "4"}


def test_task_delete_missing_can_delete_empty_complete_result(tmp_path):
    db.close_current()
    db.init_db(tmp_path / "regression.db")
    aid = AccountRepo.upsert(uid="u1")
    cref = CourseRepo.upsert(aid, "c1", "k1", "课程")
    chref = ChapterRepo.upsert(cref, "ch1", "kid1", "章节", 0)
    TaskRepo.upsert(cref, chref, {
        "task_key": "t1", "task_type": "video", "title": "视频",
    })
    assert TaskRepo.delete_missing(cref, chref, set(), allow_empty=True) == 1
    assert TaskRepo.list_for_course(cref) == []
    db.close_current()


def test_worker_session_uses_independent_http_client(tmp_path):
    db.close_current()
    db.init_db(tmp_path / "regression.db")
    aid = AccountRepo.upsert(uid="u2", cookies={"sid": "x"})
    manager = AccountManager()
    parent = manager.get(aid)
    worker = manager.worker_session(aid)
    assert parent is not None and worker is not None
    assert parent.client is not worker.client
    parent.close()
    worker.close()
    db.close_current()
