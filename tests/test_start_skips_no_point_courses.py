# -*- coding: utf-8 -*-
"""开始刷课时的「未同步」判定：已同步但 0 任务点的课不能把整批拦下。"""

from __future__ import annotations

from app.core import db
from app.core.repo import AccountRepo, ChapterRepo, CourseRepo


def _seed(tmp_path):
    db.close_current()
    db.init_db(tmp_path / "start_check.db")
    aid = AccountRepo.upsert(uid="u_start", phone="u_start", extra={"name": "开始刷课测试"})
    return aid


def _course(aid: int, cid: str, name: str, *, total: int, status: str) -> int:
    ref = CourseRepo.upsert(aid, cid, "l" + cid, name, status=status)
    CourseRepo.set_counts(ref, total, 0, status)
    return ref


def test_unsynced_and_no_point_courses_are_classified_separately(tmp_path):
    """有章节/已标 empty 的 0 任务点课 → no_points；没章节的 → unsynced。"""
    from app.ui.pages.course_page import classify_unstartable

    aid = _seed(tmp_path)
    ref_task = _course(aid, "c1", "有任务的课", total=5, status="running")
    ref_empty_ch = _course(aid, "c2", "有章节但0任务点", total=0, status="running")
    ChapterRepo.upsert(ref_empty_ch, "ch1", "k1", "第一章", 1)
    ref_empty = _course(aid, "c3", "标了empty的课", total=0, status="empty")
    ref_unsynced = _course(aid, "c4", "从来没同步的课", total=0, status="running")

    unsynced, no_points = classify_unstartable(
        [ref_task, ref_empty_ch, ref_empty, ref_unsynced])

    assert ref_task not in unsynced and ref_task not in no_points
    assert no_points == [ref_empty_ch, ref_empty]
    assert unsynced == [ref_unsynced]
    db.close_current()


def test_all_synced_zero_task_courses_do_not_block_start(tmp_path):
    """全选里只有「已同步但 0 任务点」的课 → 不应被当成未同步（旧逻辑会整批拦下）。"""
    from app.ui.pages.course_page import classify_unstartable

    aid = _seed(tmp_path)
    refs = []
    for i in range(3):
        r = _course(aid, f"e{i}", f"空课{i}", total=0, status="running")
        ChapterRepo.upsert(r, f"ch{i}", f"k{i}", "第一章", 1)
        refs.append(r)

    unsynced, no_points = classify_unstartable(refs)
    assert unsynced == []
    assert sorted(no_points) == sorted(refs)
    db.close_current()


def test_course_with_tasks_but_zero_total_points_is_usable(tmp_path):
    """服务端汇总 0/0 但本地确实抓到了任务点 → 算「有任务」，不能当未同步拦下。"""
    from app.core.repo import TaskRepo
    from app.ui.pages.course_page import classify_unstartable

    aid = _seed(tmp_path)
    ref = _course(aid, "t0", "有任务但total=0", total=0, status="running")
    chref = ChapterRepo.upsert(ref, "ch0", "k0", "第一章", 1)
    TaskRepo.upsert(ref, chref, {
        "task_key": "job1", "task_type": "video", "title": "视频1",
        "object_id": "o1", "job_id": "j1", "knowledge_id": "k0", "duration": 60,
    })
    unsynced, no_points = classify_unstartable([ref])
    assert unsynced == []
    assert no_points == []
    db.close_current()


def test_start_flow_uses_classifier_and_skips_no_point_courses():
    """源码断言：_start_with_mode 必须走 classify_unstartable，且把 no_points 剔掉再 emit。"""
    import inspect

    from app.ui.pages import course_page

    src = inspect.getsource(course_page.CoursePage._start_with_mode)
    assert "classify_unstartable(refs)" in src
    assert "no_points" in src
    assert "refs = [r for r in refs if r not in set(no_points)]" in src
