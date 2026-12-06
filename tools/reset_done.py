# -*- coding: utf-8 -*-
"""手动校准任务状态（模糊重置容易误伤，所以支持精确匹配）。

用法：
  python tools/reset_done.py --list                       # 只列出已完成的任务
  python tools/reset_done.py 思维定势                       # 模糊匹配，把 done 重置为 pending
  python tools/reset_done.py 4.思维定势——优化.pdf --exact   # 标题必须完全一致

为什么加 --exact：`思维定势` 会同时命中
  - 4.思维定势(2).mp4        （视频，想重置）
  - 4.思维定势——优化.pdf      （文档，本来已完成）
一起重置就会白刷一遍。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core import db  # noqa: E402

db.init_db()

from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402

EXTS = (".mp4", ".pdf", ".ppt", ".pptx", ".doc", ".docx")


def _norm(title: str) -> str:
    """去掉扩展名和空白，用于比较。"""
    t = (title or "").strip()
    for ext in EXTS:
        if t.lower().endswith(ext):
            t = t[: -len(ext)]
    return t.replace(" ", "")


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    kw = args[0] if args else ""
    exact = "--exact" in flags
    only_list = "--list" in flags

    acct = AccountRepo.list_all()[-1]
    courses = [c for c in CourseRepo.list_for_account(acct["id"]) if "创新创业" in c["name"]]
    if not courses:
        print("没找到课程")
        return 1
    c = courses[0]
    tasks = TaskRepo.list_for_course(c["id"])
    print(f"课程「{c['name']}」共 {len(tasks)} 个任务")

    if only_list or not kw:
        done = [t for t in tasks if t["status"] == "done"]
        print(f"\n已完成（{len(done)} 个）：")
        for t in done:
            print(f"  {t['task_type']:9} {t['title'][:42]:44} att={t['attempts']}")
        pend = [t for t in tasks if t["status"] == "pending"]
        print(f"\n待完成 {len(pend)} 个")
        if not kw:
            print("\n要重置请带关键词；多个同名任务请加 --exact")
        return 0

    if exact:
        hits = [t for t in tasks if _norm(t["title"]) == _norm(kw)]
    else:
        hits = [t for t in tasks if kw in (t["title"] or "")]
    if not hits:
        print(f"没有标题匹配「{kw}」的任务")
        return 1

    print(f"\n匹配（{'精确' if exact else '模糊'}）{len(hits)} 个：")
    for t in hits:
        print(f"  {t['task_type']:9} {t['title'][:42]:44} 状态={t['status']}")

    changed = 0
    for t in hits:
        if t["status"] == "done":
            TaskRepo.set_status(int(t["id"]), "pending", "手动重置")
            changed += 1
            print(f"  -> 重置为 pending: {t['title'][:38]}")
    print(f"\n共重置 {changed} 个")
    if not exact and len(hits) > 1:
        print("⚠️ 模糊匹配命中多个，怕误伤请改用 --exact")
    return 0


if __name__ == "__main__":
    sys.exit(main())
