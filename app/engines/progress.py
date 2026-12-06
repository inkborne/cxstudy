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


def _clamp_done(done: int, total: int) -> int:
    """把完成数钳到 ≤ 总数。

    学习通服务端偶发自相矛盾的任务点计数（实测「已完成任务点 96/93」，
    完成数大于总数——通常是任务点被删改后历史完成记录未同步），原样存库后
    会让进度显示成「119 / 116」这种不可能的数字。展示/汇总层统一钳制，
    保证 done ≤ total；get_server_progress 仍保留原始值供日志诊断。
    """
    if total >= 0 and done > total:
        return total
    return done


def course_progress(course_ref: int, weighted: bool = True) -> dict:
    course = CourseRepo.get(course_ref) or {}
    tasks = TaskRepo.list_for_course(course_ref)
    total = len(tasks)
    done = sum(1 for t in tasks if t["status"] == "done")
    server_total = int(course.get("total_points") or 0)
    server_done = int(course.get("done_points") or 0)
    if server_total > 0:
        total, done = server_total, _clamp_done(server_done, server_total)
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
    total = sum(c["total_points"] or 0 for c in courses)
    done = sum(_clamp_done(c["done_points"] or 0, c["total_points"] or 0)
               for c in courses)
    return {
        "account_id": account_id,
        "courses": len(courses),
        "total": total,
        "done": done,
        "percent": _percent(done, total),
    }


def global_progress() -> dict:
    from ..core import db

    row = db.query_one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(total_points),0) AS total, "
        "COALESCE(SUM(MIN(done_points,total_points)),0) AS done "
        "FROM course WHERE enabled=1"
    )
    total = int(row["total"] or 0)
    done = int(row["done"] or 0)
    return {"courses": int(row["n"] or 0), "total": total, "done": done,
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
    # 全局只统计启用中的账号课程；done 钳到 ≤ total（服务端偶发 96/93 类矛盾计数）
    row = db.query_one(
        """SELECT COALESCE(SUM(c.total_points),0) AS total,
                  COALESCE(SUM(MIN(c.done_points,c.total_points)),0) AS done
           FROM course c JOIN account a ON a.id=c.account_id WHERE c.enabled=1"""
    )
    total, done = int(row["total"] or 0), int(row["done"] or 0)
    return {
        "global": {"total": total, "done": done, "percent": _percent(done, total)},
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
