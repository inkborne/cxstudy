# -*- coding: utf-8 -*-
"""查一个作业页里到底有几个答题区块（分页/分组/子题）。"""

from __future__ import annotations

import re
import sys
from collections import Counter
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
    kw = sys.argv[1] if len(sys.argv) > 1 else "任务1.2"
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]
    t = [x for x in TaskRepo.list_for_course(c["id"]) if kw == (x.get("title") or "")]
    if not t:
        t = [x for x in TaskRepo.list_for_course(c["id"]) if kw in (x.get("title") or "")]
    if not t:
        print(f"没找到「{kw}」")
        return 1
    task = t[0]
    print(f"作业: {task['title']}  status={task['status']}  kid={task['knowledge_id']}")

    solver = QuizSolver(s, a["id"])
    entry = solver._entry_from_browser(c, task)
    print(f"入口: {entry}")
    page = solver._fetch_work_page(c, task, entry)
    if not page or page.startswith("HTTP_ERROR"):
        print(f"作业页拉取失败: {page[:40]}")
        return 1
    (ROOT / "_work_task12.html").write_text(page, encoding="utf-8")
    print(f"作业页 {len(page)} 字节\n")

    # 统计各种「区块」标记
    print("=== 题目块统计 ===")
    print("  singleQuesId:", len(re.findall(r'class="singleQuesId"', page)))
    print("  TiMu:", len(re.findall(r'class="[^"]*TiMu', page)))
    print("  【XX题】:", dict(Counter(re.findall(r"【(单选题|多选题|判断题|简答题|填空题)】", page))))
    print("  name=answer{id} 隐藏域:", len(set(re.findall(r'name="answer(\d+)"', page))))
    print("  answerwqbid:", re.findall(r'name="answerwqbid"[^>]*value="([^"]*)"', page)[:1])

    # 分页 / 分组标记
    print("\n=== 分页与分组标记 ===")
    for pat in ("name=\"page\"", "pageCount", "totalPage", "section", "group",
                "part", "subQuestion", "子题", "第.*部分"):
        n = len(re.findall(pat, page))
        if n:
            print(f"  {pat!r}: {n} 次")

    # 实际解析出的题目
    from app.engines.fontdecode import build_map, extract_font

    mapping = build_map(extract_font(page), account_id=a["id"])
    qs = solver._parse_questions(page, mapping)
    print(f"\n=== 解析到 {len(qs)} 道题 ===")
    for i, q in enumerate(qs, 1):
        print(f"  {i:2}. [type={q['type']}] qid={q['qid']} {q['stem'][:52]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
