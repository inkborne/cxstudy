# -*- coding: utf-8 -*-
"""预同步：按课程名关键字同步章节/任务点（给指定数据目录用）。

    set CX_DATA_DIR=<data 目录>
    python tools/presync.py 单片机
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
from app.engines.account import AccountSession  # noqa: E402
from app.engines.course import CourseSync  # noqa: E402


def main() -> int:
    keyword = sys.argv[1] if len(sys.argv) > 1 else ""
    print("db:", paths.DB_PATH)
    accounts = AccountRepo.list_all()
    if not accounts:
        print("no account")
        return 1
    acc = accounts[0]
    courses = CourseRepo.list_for_account(acc["id"])
    targets = [c for c in courses if keyword and keyword in c["name"]]
    if not targets:
        print(f"no course matched {keyword!r}; first 6:",
              [(c["id"], c["name"]) for c in courses[:6]])
        return 1
    print("targets:", [(c["id"], c["name"], c["total_points"]) for c in targets])
    sync = CourseSync(AccountSession(acc))
    for course in targets[:1]:
        result = sync.sync_course_detail(course["id"])
        counts = TaskRepo.counts(course["id"])
        print("sync:", result, "tasks:", counts)
        for t in TaskRepo.list_for_course(course["id"])[:6]:
            print(f"   [{t['task_type']:8}] {t['title'][:36]!r} dur={t['duration']:.0f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
