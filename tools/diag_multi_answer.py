# -*- coding: utf-8 -*-
"""扒项目九页面里收集答案的 JS，看多选题到底用什么分隔符。"""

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
    task = [t for t in TaskRepo.list_for_course(c["id"])
            if t["task_type"] == "quiz" and "项目九" in (t.get("title") or "")][0]
    solver = QuizSolver(s, a["id"])
    entry = solver._entry_from_browser(c, task)
    page = solver._fetch_work_page(c, task, entry)
    out = ROOT / "_work9.html"
    out.write_text(page, encoding="utf-8")
    print(f"作业页 {len(page)} 字节 -> {out.name}\n")

    print("=== 找答案拼接逻辑 ===")
    patterns = [
        r"(?:answerStr|answers|answerAll|myAnswer)\s*[+]?=\s*[^;]{0,160}",
        r"join\(([^)]{0,20})\)",
        r"\$\(.?['\"]?#answer[A-Za-z]*['\"]?\)[^;]{0,100}",
        r"answertype\d+[^;]{0,120}",
    ]
    seen = set()
    for pat in patterns:
        for m in list(re.finditer(pat, page))[:6]:
            t = re.sub(r"\s+", " ", m.group(0))[:150]
            if t in seen:
                continue
            seen.add(t)
            print(f"  {t}")

    print("\n=== 多选题的 li 结构 ===")
    m = re.search(r'(<div class="singleQuesId"[^>]*>\s*<div class="TiMu[^>]*>\s*'
                  r'(?:(?!singleQuesId).){0,4000}?qtype="1".{0,2000}?</ul>)', page, re.S)
    if m:
        seg = re.sub(r"\s+", " ", m.group(1))
        print(seg[:1600])
    else:
        print("  没找到 qtype=1 的题目块")

    print("\n=== checkbox / 多选 input ===")
    for m in list(re.finditer(r'<input[^>]+type=["\']checkbox["\'][^>]*>', page))[:8]:
        print("  ", m.group(0)[:160])
    print("\n=== 提交函数 jqote 模板里答案相关字段 ===")
    for m in list(re.finditer(r"answer\{?\$?[^,;}]{0,60}", page))[:10]:
        t = re.sub(r"\s+", " ", m.group(0))[:110]
        print("  ", t)
    return 0


if __name__ == "__main__":
    sys.exit(main())
