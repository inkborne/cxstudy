# -*- coding: utf-8 -*-
"""测验完成判定必须以服务端交卷证据为准（不能由章节完成推导）。"""

from __future__ import annotations

from app.constants import TaskType
from app.engines.chaoxing_api import ChaoxingAPI


def _quiz_card(quiz_filed=None, **att) -> dict:
    base = {
        "task_type": TaskType.QUIZ.value,
        "has_job": False,
        "filed": False,
        "extra": {"property": {}, "quiz_filed": quiz_filed},
    }
    base.update(att)
    return base


def test_quiz_card_without_fields_is_unknown_not_false():
    """卡片没有交卷字段时必须返回 None（未知）。

    返回 False → 已交卷的卷子每轮被重开重交；
    返回 True  → 就是「假完成」（题没答却显示已完成）。
    """
    assert ChaoxingAPI.task_completion(_quiz_card()) is None


def test_quiz_card_with_filed_evidence_is_done():
    assert ChaoxingAPI.task_completion(_quiz_card(quiz_filed=True)) is True


def test_quiz_card_with_explicit_not_submitted_is_pending():
    assert ChaoxingAPI.task_completion(_quiz_card(quiz_filed=False)) is False


def test_chapter_complete_must_not_mark_quiz_done(tmp_path):
    """章节任务点已完成 ≠ 测验交过卷：_precheck 不能靠它把测验标 done。"""
    from app.core import db
    from app.core.repo import AccountRepo, ChapterRepo, CourseRepo, TaskRepo

    db.close_current()
    db.init_db(tmp_path / "quiz_authority.db")
    aid = AccountRepo.upsert(uid="u_auth", phone="u_auth", extra={"name": "服务端为准"})
    cref = CourseRepo.upsert(aid, "c1", "cl1", "服务端为准课")
    ch = ChapterRepo.upsert(cref, "k1", "k1", "第1章", 1)
    vid = TaskRepo.upsert(cref, ch, {"task_key": "v1_video", "task_type": "video",
                                     "title": "视频", "duration": 100.0})
    qz = TaskRepo.upsert(cref, ch, {"task_key": "w1_quiz", "task_type": "quiz",
                                    "title": "测验", "extra": {"workid": "w1"}})
    TaskRepo.set_status(vid, "done")
    # 测验仍然是待处理：不能被「章节已完成」推导成 done
    row = db.query_one("SELECT status FROM task WHERE id=?", (qz,))
    assert row["status"] != "done"
    db.close_current()
