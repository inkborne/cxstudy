# -*- coding: utf-8 -*-
"""用页面里的真实题干验证解码准确率（不硬编码样本）。"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402
from app.engines.fontdecode import build_map, decode, extract_font  # noqa: E402
from app.engines.quiz import QuizSolver, _strip_tags  # noqa: E402


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]
    qs = [t for t in TaskRepo.list_for_course(c["id"]) if t["task_type"] == "quiz"]
    task = qs[0]
    solver = QuizSolver(s, a["id"])
    entry = solver._entry_from_browser(c, task)
    page = solver._fetch_work_page(c, task, entry)
    print(f"作业页 {len(page)} 字节")

    t0 = time.time()
    mapping = build_map(extract_font(page), account_id=a["id"])
    print(f"映射 {len(mapping)} 条，耗时 {time.time()-t0:.1f}s\n")

    print("=== 解码后的真实题干 ===")
    for m in re.finditer(r'fontLabel[^>]*>(.*?)</div>', page, re.S):
        raw = _strip_tags(m.group(1))
        raw = re.sub(r"^\s*\d+\s*", "", raw).strip()
        got = decode(raw, mapping)
        print(f"  原文: {raw[:80]}")
        print(f"  还原: {got[:80]}")
        print()

    print("=== 选项 ===")
    for m in list(re.finditer(r'aria-label=["\']([^"\']+)["\']', page))[:8]:
        raw = m.group(1)
        print(f"  {raw[:40]}  ->  {decode(raw, mapping)[:40]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
