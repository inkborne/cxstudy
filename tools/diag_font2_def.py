# -*- coding: utf-8 -*-
"""找 CXHackSafariFont 这个第二混淆字体的定义位置。"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402
from app.engines.quiz import QuizSolver  # noqa: E402


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]
    qs = [t for t in TaskRepo.list_for_course(c["id"]) if t["task_type"] == "quiz"]
    task = qs[0]
    solver = QuizSolver(s, a["id"])
    entry = solver._entry_from_browser(c, task)
    page = solver._fetch_work_page(c, task, entry)
    (ROOT / "_workpage.html").write_text(page, encoding="utf-8")
    print(f"作业页 {len(page)} 字节，已存 _workpage.html\n")

    for m in re.finditer(r"CXHackSafariFont", page):
        i = m.start()
        print(f"--- 位置 {i} ---")
        print(re.sub(r"\s+", " ", page[max(0, i - 260):i + 320]))
        print()
    # 找出所有 base64 字体与 ttf 引用
    print("=== 所有 base64 块 ===")
    for m in re.finditer(r"base64,([A-Za-z0-9+/=]{200,})", page):
        print(f"  位置 {m.start()} 长度 {len(m.group(1))}")
    print("=== 所有 @font-face ===")
    for m in re.finditer(r"@font-face[^}]{0,200}", page):
        print("  ", re.sub(r"\s+", " ", m.group(0))[:180])
    return 0


if __name__ == "__main__":
    sys.exit(main())
