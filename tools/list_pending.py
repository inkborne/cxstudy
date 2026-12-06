# -*- coding: utf-8 -*-
"""列出每门课「服务端还没完成」的具体章节——只列真正待刷的。

    set CX_DATA_DIR=dist\\data
    python tools/list_pending.py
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


def main() -> int:
    acc = AccountRepo.list_all()[-1]
    session = AccountSession(acc)
    courses = CourseRepo.list_for_account(acc["id"])
    print(f"账号 {acc['uid']}（{acc.get('remark') or ''}），{len(courses)} 门课\n")

    need_total = 0
    for c in courses:
        try:
            prog = session.api.get_server_progress(c["course_id"], c["clazz_id"])
        except Exception as exc:
            print(f"! {c['name'][:20]} 查询失败 {exc}")
            continue
        if not prog.get("ok"):
            continue                      # 归档课程，跳过
        done, total = prog.get("done") or 0, prog.get("total") or 0
        pending = prog.get("pending_by_kid") or {}
        left = total - done
        if left <= 0:
            continue

        need_total += left
        chapters = ChapterRepo.list_for_course(c["id"])
        by_kid = {str(ch.get("knowledge_id") or ""): ch for ch in chapters}
        items = []
        for kid, n in pending.items():
            if n <= 0:
                continue
            ch = by_kid.get(kid) or {}
            tasks = [t for t in TaskRepo.list_for_course(c["id"])
                     if str(t.get("knowledge_id") or "") == kid]
            types = "+".join(sorted({t["task_type"] for t in tasks})) or "-"
            chapter_idx = ch.get("chapter_idx")
            items.append((chapter_idx if chapter_idx is not None else 999,
                          n, ch.get("name") or kid, types, ch.get("id")))
        items.sort(key=lambda x: x[0])

        print(f"■ {c['name']}  clazz={c['clazz_id']}  服务端 {done}/{total}（还差 {left}）")
        for idx, n, name, types, ch_id in items[:12]:
            print(f"    第{idx}章 {name[:30]:32} 待完成 {n} 个 [{types}]")
        if len(items) > 12:
            print(f"    … 还有 {len(items) - 12} 章")
        print()

    print(f"合计待完成：{need_total} 个任务点")
    return 0


if __name__ == "__main__":
    sys.exit(main())
