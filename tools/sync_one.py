# -*- coding: utf-8 -*-
"""同步单门课程并打印任务点明细（验证 cards 解析）。

    python tools/sync_one.py [course_index] [max_chapters]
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

from app.core.repo import AccountRepo, ChapterRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402
from app.engines.course import CourseSync  # noqa: E402


def main() -> int:
    idx = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    acc = AccountRepo.list_all()[0]
    course = CourseRepo.list_for_account(acc["id"])[idx]
    print(f"course: {course['name']} ({course['course_id']}/{course['clazz_id']}) "
          f"cpi={course.get('cpi')}")

    sync = CourseSync(AccountSession(acc))
    stat = sync.sync_course_detail(course["id"], limit_chapters=limit)
    print("stat:", stat)

    chapters = ChapterRepo.list_for_course(course["id"])
    print(f"chapters: {len(chapters)}")
    tasks = TaskRepo.list_for_course(course["id"])
    print(f"tasks: {len(tasks)}")
    from collections import Counter

    print("by type:", dict(Counter(t["task_type"] for t in tasks)))
    for t in tasks[:12]:
        ex = t.get("extra") or {}
        print(f"  [{t['task_type']:8}] {t['title'][:34]!r:38} dur={t['duration']:.0f} "
              f"obj={str(t['object_id'])[:12]:12} job={t['job_id'][:22]:22} "
              f"module={ex.get('module')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
