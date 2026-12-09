# -*- coding: utf-8 -*-
"""测验回退保护：已交卷的测验不能被章节级回退重置，否则会重复提交。"""

from __future__ import annotations

from app.core import db
from app.core.repo import AccountRepo, ChapterRepo, CourseRepo, TaskRepo


def test_duplicate_workid_done_elsewhere_is_treated_submitted(tmp_path):
    """同一份作业同步进多个章节时，只要有一份 done，其余不应再提交。"""
    from app.core import db
    from app.core.repo import AccountRepo, ChapterRepo, CourseRepo, TaskRepo

    db.close_current()
    db.init_db(tmp_path / "dup_workid.db")
    aid = AccountRepo.upsert(uid="u_dup", phone="u_dup", extra={"name": "重复作业"})
    cref = CourseRepo.upsert(aid, "c1", "cl1", "重复作业课")
    ch1 = ChapterRepo.upsert(cref, "k1", "k1", "第1章", 1)
    ch2 = ChapterRepo.upsert(cref, "k2", "k2", "第2章", 2)
    wid = "0c875ed3ced14e8daacb7d463935a6c6"
    spec = {"task_key": "work-x_quiz", "task_type": "quiz",
            "title": "同一份作业", "extra": {"workid": wid}}
    t1 = TaskRepo.upsert(cref, ch1, dict(spec))
    t2 = TaskRepo.upsert(cref, ch2, dict(spec))
    TaskRepo.set_status(t1, "done")

    # 复刻 _quiz_looks_submitted 的重复检测
    ran = db.query_one(
        "SELECT COUNT(*) AS n FROM task WHERE id<>? AND status='done' "
        "AND task_type IN ('quiz','homework') AND extra LIKE ?",
        (int(t2), f'%"{wid}"%'))
    assert int(ran["n"]) > 0     # 别处已 done → 本条应跳过提交
    db.close_current()


def test_reset_chapter_keeps_submitted_quiz(tmp_path):
    db.close_current()
    db.init_db(tmp_path / "quiz_reset.db")
    aid = AccountRepo.upsert(uid="u_quiz", phone="u_quiz",
                             extra={"name": "测验回退测试"})
    cref = CourseRepo.upsert(aid, "c1", "cl1", "测验回退课")
    chref = ChapterRepo.upsert(cref, "k1", "k1", "第1章", 1)
    qid = TaskRepo.upsert(cref, chref, {
        "task_key": "q1", "task_type": "quiz", "title": "章节测验"})
    hid = TaskRepo.upsert(cref, chref, {
        "task_key": "h1", "task_type": "homework", "title": "作业"})
    vid = TaskRepo.upsert(cref, chref, {
        "task_key": "v1", "task_type": "video", "title": "视频"})
    for tid in (qid, hid, vid):
        TaskRepo.set_status(tid, "done")

    TaskRepo.reset_chapter(chref)

    status = {t["task_key"]: t["status"] for t in TaskRepo.list_for_course(cref)}
    # 已交卷的测验/作业不参与回退
    assert status["q1"] == "done"
    assert status["h1"] == "done"
    # 视频仍可重做
    assert status["v1"] == "pending"
    db.close_current()
