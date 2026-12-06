# -*- coding: utf-8 -*-
"""找一个「单任务点章节」用来验证：完成它服务端就应该 +1。

    set CX_DATA_DIR=dist\\data
    python tools/find_single.py [课程关键字]
"""

from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


def main() -> int:
    keyword = sys.argv[1] if len(sys.argv) > 1 else "可编程"
    accounts = AccountRepo.list_all()
    acc = accounts[-1]
    session = AccountSession(acc)
    courses = [c for c in CourseRepo.list_for_account(acc["id"]) if keyword in c["name"]]
    course = courses[0]
    print(f"account={acc['uid']} course={course['name']} clazz={course['clazz_id']}")

    prog = session.api.get_server_progress(course["course_id"], course["clazz_id"])
    pending = prog.get("pending_by_kid") or {}
    print(f"服务端 {prog.get('done')}/{prog.get('total')}，有 {len(pending)} 个章节有数据")

    tasks = TaskRepo.list_for_course(course["id"])
    by_ch: dict = defaultdict(list)
    for t in tasks:
        by_ch[t.get("chapter_ref")].append(t)

    print(f"\n共 {len(tasks)} 个任务点，分布在 {len(by_ch)} 个章节里：")
    singles, multis = [], []
    for ch_ref, items in by_ch.items():
        kid = str(items[0].get("knowledge_id") or "")
        pend = pending.get(kid)
        types = "+".join(sorted({i["task_type"] for i in items}))
        line = (f"  chapter_ref={ch_ref} kid={kid} 任务={len(items)} [{types}] "
                f"服务端待完成={pend}")
        if len(items) == 1:
            singles.append((items[0], line))
        else:
            multis.append((items, line))

    print("\n=== 单任务点的章节（可直接验证 +1） ===")
    for item, line in singles[:6]:
        print(line, "|", item["title"][:30])
    print("\n=== 多任务点的章节（要全部做完才算） ===")
    for items, line in multis[:6]:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
