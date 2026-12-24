# -*- coding: utf-8 -*-
"""进度管理：四级进度体系 + 断点续传支撑。

进度一律由服务端确认过的本地任务状态推导，不做「虚拟进度」。
加权：默认每个任务点 weight=1（等价官方计数）；配置了不同权重则按权重占比。
"""

from __future__ import annotations

from ..core.repo import CourseRepo, SnapshotRepo, TaskRepo


def _percent(done: float, total: float) -> float:
    if not total:
        return 0.0
    return round(max(0.0, min(100.0, done / total * 100.0)), 1)


def _normalize_counts(done: int, total: int) -> tuple[int, int]:
    """统一进度口径：total 不允许负值，done 钳到 [0, total]。"""
    try:
        total = int(total or 0)
    except (TypeError, ValueError):
        total = 0
    try:
        done = int(done or 0)
    except (TypeError, ValueError):
        done = 0
    total = max(0, total)
    done = max(0, min(done, total))
    return done, total


def _clamp_done(done: int, total: int) -> int:
    """把完成数钳到 ≤ 总数。"""
    return _normalize_counts(done, total)[0]


def course_progress(course_ref: int, weighted: bool = True) -> dict:
    course = CourseRepo.get(course_ref) or {}
    tasks = TaskRepo.list_for_course(course_ref)
    total = len(tasks)
    done = sum(1 for t in tasks if t["status"] == "done")
    raw_total = int(course.get("total_points") or 0)
    raw_done = int(course.get("done_points") or 0)
    server_done_n, server_total_n = _normalize_counts(raw_done, raw_total)
    if raw_total > 0:
        total, done = server_total_n, server_done_n
        pct = _percent(done, total)
    elif weighted and total:
        w_total = sum(float(t["weight"] or 1.0) for t in tasks)
        w_done = sum(float(t["weight"] or 1.0) for t in tasks if t["status"] == "done")
        pct = _percent(w_done, w_total)
    else:
        pct = _percent(done, total)
    by_type: dict[str, dict] = {}
    for t in tasks:
        row = by_type.setdefault(t["task_type"], {"total": 0, "done": 0})
        row["total"] += 1
        if t["status"] == "done":
            row["done"] += 1
    return {
        "course_ref": course_ref,
        "total": total,
        "done": done,
        "percent": pct,
        "by_type": by_type,
    }


def chapter_progress(course_ref: int) -> list[dict]:
    tasks = TaskRepo.list_for_course(course_ref)
    buckets: dict[int | None, dict] = {}
    for t in tasks:
        key = t.get("chapter_ref")
        row = buckets.setdefault(key, {
            "chapter_ref": key,
            "chapter_name": t.get("chapter_name") or "未分章",
            "chapter_idx": t.get("chapter_idx") or 0,
            "total": 0, "done": 0,
        })
        row["total"] += 1
        if t["status"] == "done":
            row["done"] += 1
    out = list(buckets.values())
    for row in out:
        row["percent"] = _percent(row["done"], row["total"])
    out.sort(key=lambda r: (r["chapter_idx"] or 0))
    return out


def account_progress(account_id: int) -> dict:
    courses = CourseRepo.list_for_account(account_id)
    total = 0
    done = 0
    for c in courses:
        d, t = _normalize_counts(c.get("done_points") or 0, c.get("total_points") or 0)
        done += d
        total += t
    return {
        "account_id": account_id,
        "courses": len(courses),
        "total": total,
        "done": done,
        "percent": _percent(done, total),
    }


def global_progress() -> dict:
    """总学习进度（全应用唯一口径）。

    统计**本地已同步的全部课程**（所有账号下的每一门课，不论是否勾选参与刷课、是否已完成），
    完成/总数均取课程的服务端任务点口径 ``done_points / total_points``，并把 done 钳到 ≤ total。
    桌面端顶部「总学习进度」、运行监控「全局」、网页端 ``/api/summary``、后台概览的
    ``study_percent / study_done / study_total`` 全部调用本函数，保证多端数字与总任务点一致；
    每门课的百分比仍按各自 ``done/total`` 计算（课程页、查课页、后台课程进度）。
    """
    from ..core import db

    rows = db.query("SELECT total_points, done_points FROM course")
    total = 0
    done = 0
    for r in rows:
        d, t = _normalize_counts(r["done_points"] or 0, r["total_points"] or 0)
        done += d
        total += t
    n = len(rows)
    return {"courses": int(n), "total": total, "done": done,
            "percent": _percent(done, total)}


def progress_report(account_id: int | None = None) -> dict:
    """一次广播用的完整进度快照（全局 + 账号 + 课程）。"""
    from ..core import db
    from ..core.repo import AccountRepo

    accounts = []
    target = [AccountRepo.get(account_id)] if account_id else AccountRepo.list_all()
    for acc in target:
        if not acc:
            continue
        ap = account_progress(acc["id"])
        courses = []
        for c in CourseRepo.list_for_account(acc["id"]):
            cp = course_progress(c["id"])
            courses.append({**c, "percent": cp["percent"], "done": cp["done"], "total": cp["total"]})
        accounts.append({**ap, "uid": acc["uid"], "remark": acc.get("remark", ""),
                         "state": acc.get("state"), "course_list": courses})
    # 全局与 global_progress() 同一函数、同一口径（全部已同步课程；done 钳到 ≤ total），
    # 保证桌面顶部「总学习进度」、运行监控「全局」、网页端/后台看到的是同一组数字。
    g = global_progress()
    return {
        "global": {"courses": g["courses"], "total": g["total"], "done": g["done"], "percent": g["percent"]},
        "accounts": accounts,
    }


# ------------------------------------------------------------------ 断点
def save_checkpoint(task_id: int, position: float, last_node: str = "",
                    run_state: str = "running") -> None:
    SnapshotRepo.upsert(task_id, position, last_node, run_state)


def load_checkpoint(task_id: int) -> dict:
    return SnapshotRepo.get(task_id) or {"task_ref": task_id, "position": 0.0,
                                         "last_node": "", "run_state": "idle"}


def clear_checkpoint(task_id: int) -> None:
    SnapshotRepo.clear(task_id)


def next_pending_task(course_ref: int) -> dict | None:
    """断点续传：按章节顺序取第一个未完成任务点。"""
    tasks = TaskRepo.list_for_course(course_ref, pending_only=True)
    return tasks[0] if tasks else None
