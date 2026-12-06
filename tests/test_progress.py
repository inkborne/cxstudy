# -*- coding: utf-8 -*-
"""进度体系单测：四级进度、加权、断点续传取任务。"""

from __future__ import annotations

import pytest

from app.core import db
from app.core.repo import AccountRepo, CourseRepo, TaskRepo
from app.engines import progress as P


@pytest.fixture()
def seeded(tmp_path):
    db.close_current()
    db.init_db(tmp_path / "p.db")
    aid = AccountRepo.upsert("u1", cookies={})
    cref = CourseRepo.upsert(aid, "c1", "cl1", "线性代数")
    ids = []
    for i, ttype in enumerate(["video", "video", "quiz", "document"]):
        ids.append(TaskRepo.upsert(cref, None, {
            "task_key": f"k{i}", "task_type": ttype, "title": f"任务{i}",
            "duration": 100,
        }))
    yield aid, cref, ids
    db.close_current()


def test_course_progress_counts(seeded):
    _aid, cref, ids = seeded
    TaskRepo.set_status(ids[0], "done")
    TaskRepo.set_status(ids[1], "done")
    p = P.course_progress(cref)
    assert p["total"] == 4
    assert p["done"] == 2
    assert p["percent"] == 50.0
    assert p["by_type"]["video"] == {"total": 2, "done": 2}


def test_course_progress_prefers_server_counts(seeded):
    _aid, cref, ids = seeded
    TaskRepo.set_status(ids[0], "done")
    TaskRepo.set_status(ids[1], "done")
    CourseRepo.set_counts(cref, total=9, done=7)
    p = P.course_progress(cref)
    assert p["total"] == 9
    assert p["done"] == 7
    assert p["percent"] == pytest.approx(77.8)


def test_skipped_is_not_completed(seeded):
    _aid, cref, ids = seeded
    TaskRepo.set_status(ids[0], "skipped", "题型不支持")
    p = P.course_progress(cref)
    assert p["done"] == 0
    assert p["percent"] == 0.0
    assert TaskRepo.counts(cref) == {"total": 4, "done": 0}


def test_weighted_progress(seeded):
    _aid, cref, ids = seeded
    db.execute("UPDATE task SET weight=2 WHERE id=?", (ids[0],))
    db.execute("UPDATE task SET weight=1 WHERE id!=?", (ids[0],))
    TaskRepo.set_status(ids[0], "done")
    weighted = P.course_progress(cref, weighted=True)
    plain = P.course_progress(cref, weighted=False)
    assert weighted["percent"] == pytest.approx(40.0)  # 2 / 5
    assert plain["percent"] == 25.0                     # 1 / 4


def test_account_and_global_progress(seeded):
    aid, cref, ids = seeded
    for tid in ids[:3]:
        TaskRepo.set_status(tid, "done")
    CourseRepo.set_counts(cref, 4, 3)
    ap = P.account_progress(aid)
    assert ap["percent"] == 75.0
    report = P.progress_report(aid)
    assert report["global"]["done"] == 3
    assert report["accounts"][0]["account_id"] == aid


def test_chapter_progress_grouping(tmp_path):
    db.close_current()
    db.init_db(tmp_path / "p2.db")
    aid = AccountRepo.upsert("u2", cookies={})
    cref = CourseRepo.upsert(aid, "c", "cl", "课")
    from app.core.repo import ChapterRepo

    ch1 = ChapterRepo.upsert(cref, "ch1", "k1", "第一章", 0)
    ch2 = ChapterRepo.upsert(cref, "ch2", "k2", "第二章", 1)
    t1 = TaskRepo.upsert(cref, ch1, {"task_key": "a", "task_type": "video"})
    TaskRepo.upsert(cref, ch2, {"task_key": "b", "task_type": "quiz"})
    TaskRepo.set_status(t1, "done")
    rows = P.chapter_progress(cref)
    assert [r["chapter_name"] for r in rows] == ["第一章", "第二章"]
    assert rows[0]["percent"] == 100.0
    assert rows[1]["percent"] == 0.0
    db.close_current()


def test_checkpoint_and_next_pending(seeded):
    _aid, cref, ids = seeded
    P.save_checkpoint(ids[0], 42.5, "playingTime=42")
    assert P.load_checkpoint(ids[0])["position"] == 42.5
    TaskRepo.set_status(ids[0], "done")
    nxt = P.next_pending_task(cref)
    assert nxt["id"] == ids[1]
