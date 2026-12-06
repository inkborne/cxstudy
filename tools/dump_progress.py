# -*- coding: utf-8 -*-
"""把所有课程的服务端 done/total 全打出来（不筛选），确认到底还差什么。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.core.repo import AccountRepo, CourseRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


def main() -> int:
    acc = AccountRepo.list_all()[-1]
    session = AccountSession(acc)
    courses = CourseRepo.list_for_account(acc["id"])
    print(f"账号 {acc['uid']}（{acc.get('remark') or ''}）\n")
    print(f"{'课程':<26} {'clazz':<11} {'服务端':<10} 待完成  状态")
    print("-" * 72)
    for c in courses:
        try:
            prog = session.api.get_server_progress(c["course_id"], c["clazz_id"])
        except Exception as exc:
            print(f"{c['name'][:24]:<26} {c['clazz_id']:<11} 查询失败   {exc}")
            continue
        done, total = prog.get("done"), prog.get("total")
        ok = prog.get("ok")
        pending = prog.get("pending_by_kid") or {}
        left = sum(v for v in pending.values() if isinstance(v, int))
        if not ok:
            state = "归档/无进度行"
        elif left == 0 and isinstance(done, int) and isinstance(total, int) and done >= total:
            state = "已完成"
        else:
            state = "待刷"
        print(f"{c['name'][:24]:<26} {c['clazz_id']:<11} "
              f"{str(done) + '/' + str(total):<10} {left:<7} {state}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
