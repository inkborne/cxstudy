# -*- coding: utf-8 -*-
"""核对 pending_only 查询为什么和预期不一致。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core import db  # noqa: E402

db.init_db()

from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402


def main() -> int:
    a = AccountRepo.list_all()[-1]
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]
    print("course id =", c["id"])

    total = db.query_one("SELECT COUNT(*) AS n FROM task WHERE course_ref=?", (c["id"],))
    notdone = db.query_one(
        "SELECT COUNT(*) AS n FROM task WHERE course_ref=? AND status NOT IN ('done','skipped')",
        (c["id"],))
    print(f"全部 {total['n']}  NOT IN(done,skipped) {notdone['n']}")

    ts = TaskRepo.list_for_course(c["id"], pending_only=True)
    all_ts = TaskRepo.list_for_course(c["id"])
    print(f"list_for_course(pending_only=True) -> {len(ts)}")
    print(f"list_for_course() -> {len(all_ts)}")
    print(f"其中 status 非 done/skipped -> {sum(1 for t in all_ts if t['status'] not in ('done', 'skipped'))}")

    # 看 status 的原始值（是否有空格）
    rows = db.query("SELECT DISTINCT status FROM task WHERE course_ref=?", (c["id"],))
    print("distinct status:", [repr(r["status"]) for r in rows])
    return 0


if __name__ == "__main__":
    sys.exit(main())
