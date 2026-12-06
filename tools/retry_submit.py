# -*- coding: utf-8 -*-
"""对一个失败的测验做完整提交（含格式化修复），看服务端认不认。

    python tools/retry_submit.py 项目五
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.core.bus import EV_LOG, bus  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402
from app.engines.quiz import QuizSolver  # noqa: E402


def main() -> int:
    kw = sys.argv[1] if len(sys.argv) > 1 else ""
    if not kw:
        print("用法: python tools/retry_submit.py <标题关键词>")
        return 1
    bus.on(EV_LOG, lambda p: print(f"  [{p['level']}] {p['module']}: {p['message'][:190]}"))
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)

    # 跨课程找：不同课程的测验标题会重名（都有「模块一测验」），所以要连课程一起选
    found: list[tuple[dict, dict]] = []
    for c in CourseRepo.list_for_account(a["id"]):
        for t in TaskRepo.list_for_course(c["id"]):
            if t["task_type"] == "quiz" and kw in (t.get("title") or ""):
                found.append((c, t))
    if not found:
        print(f"没找到标题含「{kw}」的测验")
        return 1
    if len(found) > 1:
        print(f"匹配 {len(found)} 个，取第一个：")
        for c, t in found[:6]:
            print(f"  {c['name'][:20]:22} {t['title'][:24]:26} {t['status']}")
    course, task = found[0]
    print(f"\n重试提交: [{course['name'][:22]}] {task['title']}\n")
    solver = QuizSolver(s, a["id"])
    result = solver.solve(course, task)
    print("\n=== 结果 ===")
    print(json.dumps(result, ensure_ascii=False, indent=1)[:600])
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
