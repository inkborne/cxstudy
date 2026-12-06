# -*- coding: utf-8 -*-
"""把指定课程（或全部课程）的本地任务状态重置为待完成。

    set CX_DATA_DIR=<data>
    python tools/reset_course.py <课程名关键字|all>
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402


def main() -> int:
    keyword = sys.argv[1] if len(sys.argv) > 1 else "all"
    acc = AccountRepo.list_all()[0]
    courses = CourseRepo.list_for_account(acc["id"])
    targets = courses if keyword == "all" else [c for c in courses if keyword in c["name"]]
    if not targets:
        print("no match", keyword)
        return 1
    for course in targets:
        before = TaskRepo.counts(course["id"])
        db.execute(
            "UPDATE task SET status='pending', done_at=NULL, last_error=NULL WHERE course_ref=?",
            (course["id"],))
        after = TaskRepo.counts(course["id"])
        CourseRepo.set_counts(course["id"], after["total"], 0)
        print(f"{course['name']}: {before} -> {after} (done 归零)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
