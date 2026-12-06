# -*- coding: utf-8 -*-
"""查指定课程 id 的服务端真实进度（逐个查，用于确认到底哪门课在记账）。"""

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
    keyword = sys.argv[1] if len(sys.argv) > 1 else "可编程"
    acc = AccountRepo.list_all()[0]
    session = AccountSession(acc)
    courses = [c for c in CourseRepo.list_for_account(acc["id"]) if keyword in c["name"]]
    print(f"服务端进度对照（账号 {acc['uid']}）：\n")
    for c in courses:
        try:
            s = session.api.get_server_progress(c["course_id"], c["clazz_id"])
        except Exception as exc:
            print(f"id={c['id']} {c['name'][:20]} 查询失败：{exc}")
            continue
        print(f"id={c['id']:3} clazz={c['clazz_id']:10} 本地={c['done_points']}/"
              f"{c['total_points']:<4} 服务端={s.get('done')}/{s.get('total')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
