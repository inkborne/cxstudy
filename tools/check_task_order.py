# -*- coding: utf-8 -*-
"""验证执行顺序：PPT/文档 → 测验/作业 → 视频 → 其他。

不联网，只用本地库里的任务列表模拟 run_course 的排序逻辑。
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

from app.constants import TaskType  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.study import _chapter_order  # noqa: E402

_TYPE_RANK = {
    TaskType.DOCUMENT.value: 0,
    TaskType.PPT.value: 0,
    TaskType.QUIZ.value: 1,
    TaskType.HOMEWORK.value: 1,
    TaskType.VIDEO.value: 2,
    TaskType.AUDIO.value: 2,
}


def rank(task: dict) -> int:
    return _TYPE_RANK.get(str(task.get("task_type") or ""), 3)


def main() -> int:
    a = AccountRepo.list_all()[-1]
    cs = [x for x in CourseRepo.list_for_account(a["id"]) if "可编程" in (x["name"] or "")]
    best = None
    for c in cs:
        p = TaskRepo.list_for_course(c["id"], pending_only=True)
        if p and (best is None or len(p) > len(best[0])):
            best = (p, c)
    if not best:
        print("没有待完成任务")
        return 0
    tasks, c = best
    print(f"课程 id={c['id']} {c['name'][:22]}  待完成 {len(tasks)} 个\n")

    before = [t["task_type"] for t in tasks]
    print("排序前（按 id）：")
    from collections import Counter
    print("  ", dict(Counter(before)))

    tasks.sort(key=lambda t: (rank(t), _chapter_order(t.get("chapter_idx"))))
    print("\n排序后，前 16 个执行顺序：")
    for i, t in enumerate(tasks[:16], 1):
        print(f"  {i:2}. [{rank(t)}] {t['task_type']:9} "
              f"章{_chapter_order(t.get('chapter_idx')):>3}  {(t['title'] or '')[:32]}")

    print("\n类型分布（按执行批次）：")
    seq = []
    for t in tasks:
        if not seq or seq[-1][0] != t["task_type"]:
            seq.append([t["task_type"], 1])
        else:
            seq[-1][1] += 1
    for name, n in seq:
        print(f"  [{rank({'task_type': name})}] {name:9} × {n}")

    order_ok = all(
        rank(tasks[i]) <= rank(tasks[i + 1]) for i in range(len(tasks) - 1)
    )
    print(f"\n批次单调不回头（不会视频→又回头做PPT）: {'✅' if order_ok else '❌'}")
    print(f"首类是 PPT/文档: {'✅' if rank(tasks[0]) == 0 else '❌'}  ({tasks[0]['task_type']})")
    last_rank = rank(tasks[-1])
    print(f"末类是视频/其他: {'✅' if last_rank >= 2 else '❌'}  ({tasks[-1]['task_type']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
