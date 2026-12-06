# -*- coding: utf-8 -*-
"""基准：全量同步一门课的耗时（验证 jitter 优化效果）。

    set CX_DATA_DIR=<data>
    python tools/bench_sync.py <course_index>
"""

from __future__ import annotations

import sys
import time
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
    idx = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    acc = AccountRepo.list_all()[0]
    course = CourseRepo.list_for_account(acc["id"])[idx]
    print(f"course: {course['name']} ({course['course_id']}/{course['clazz_id']})")
    sync = CourseSync(AccountSession(acc))
    t0 = time.time()
    stat = sync.sync_course_detail(course["id"], force=True)
    elapsed = time.time() - t0
    counts = TaskRepo.counts(course["id"])
    print(f"FULL elapsed={elapsed:.1f}s  stat={stat}")
    print(f"tasks={counts}")
    if stat.get("chapters"):
        print(f"per chapter = {elapsed / max(1, stat['chapters']):.2f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
