# -*- coding: utf-8 -*-
"""把所有课程的服务端真实进度拉一遍，写回本地库并打印表格。

    set CX_DATA_DIR=dist\\data
    python tools/sync_all_progress.py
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

from app.core.repo import AccountRepo, CourseRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


def main() -> int:
    acc = AccountRepo.list_all()[0]
    session = AccountSession(acc)
    courses = CourseRepo.list_for_account(acc["id"])
    print(f"账号 {acc['uid']}，共 {len(courses)} 门\n")

    need, done, noinfo = [], [], []
    for c in courses:
        try:
            s = session.api.get_server_progress(c["course_id"], c["clazz_id"])
        except Exception as exc:
            print(f"  ! {c['name'][:20]} 查询失败：{exc}")
            continue
        done_n, total_n = s.get("done"), s.get("total")
        if not s.get("ok"):
            noinfo.append((c, done_n, total_n))
            continue
        CourseRepo.set_counts(c["id"], total_n, done_n)
        row = (c, done_n, total_n)
        (done if done_n >= total_n else need).append(row)
        time.sleep(0.3)

    print("=== 已完成（服务端认可） ===")
    for c, d, t in done:
        print(f"  ✓ {c['name'][:26]:28} {d}/{t}")
    print(f"\n=== 还需要刷 ===")
    for c, d, t in need:
        print(f"  · {c['name'][:26]:28} {d}/{t}  (本地 {c['done_points']})")
    if noinfo:
        print(f"\n=== 查不到进度（课程已归档/不开放） ===")
        for c, d, t in noinfo:
            print(f"  ? {c['name'][:26]:28} 原始={d}/{t}")
    print(f"\n合计：完成 {len(done)} / 待刷 {len(need)} / 无进度 {len(noinfo)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
