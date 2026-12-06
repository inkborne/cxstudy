# -*- coding: utf-8 -*-
"""对失败的测验复现一次提交，把完整的请求字段和响应打出来。

    python tools/diag_submit_fail.py 项目五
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
from app.core.repo import AccountRepo, ConfigRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402
from app.engines.fontdecode import build_map, extract_font  # noqa: E402
from app.engines.quiz import QuizSolver, TYPE_NAMES  # noqa: E402


def main() -> int:
    kw = sys.argv[1] if len(sys.argv) > 1 else "项目五"
    bus.on(EV_LOG, lambda p: print(f"  [{p['level']}] {p['module']}: {p['message'][:200]}"))
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]
    qs = [t for t in TaskRepo.list_for_course(c["id"]) if t["task_type"] == "quiz"]
    hits = [t for t in qs if kw in (t.get("title") or "")]
    if not hits:
        print(f"没找到含「{kw}」的测验，现有：{[t['title'] for t in qs]}")
        return 1
    task = hits[0]
    print(f"测验: {task['title']} kid={task['knowledge_id']}\n")

    solver = QuizSolver(s, a["id"])
    entry = solver._entry_from_browser(c, task)
    print("入口:", entry)
    page = solver._fetch_work_page(c, task, entry)
    print(f"作业页 {len(page)} 字节\n")

    mapping = build_map(extract_font(page), account_id=a["id"])
    qs_parsed = solver._parse_questions(page, mapping)
    print(f"解析 {len(qs_parsed)} 题")
    qs_parsed = solver._restore_text(qs_parsed)
    answers = solver._solve_with_ai(qs_parsed)

    print("\n=== 题目 + AI 答案 ===")
    for i, q in enumerate(qs_parsed, 1):
        ans = answers.get(q["qid"], "(无)")
        print(f"{i:2}. [{TYPE_NAMES.get(q['type'], q['type'])}] {q['stem'][:60]}")
        for L, b in sorted(q["options"].items()):
            print(f"      {L}. {b[:50]}")
        print(f"      -> AI: {ans!r}")
        if not ans:
            print("      ⚠️ 空答案！这会让提交失败")

    # 检查有没有空答案 / 非法格式
    bad = []
    for q in qs_parsed:
        ans = answers.get(q["qid"], "")
        if not ans:
            bad.append((q["qid"], "空"))
        elif q["type"] == 0 and not (ans.strip().upper() in "ABCDEFG"):
            bad.append((q["qid"], f"单选答案非字母: {ans!r}"))
        elif q["type"] == 3 and ans.strip().lower() not in ("true", "false"):
            bad.append((q["qid"], f"判断答案非布尔: {ans!r}"))
    if bad:
        print(f"\n⚠️ 发现 {len(bad)} 个可疑答案:")
        for qid, why in bad:
            print(f"   qid={qid}: {why}")
    else:
        print("\n✅ 所有答案格式正常")
    return 0


if __name__ == "__main__":
    sys.exit(main())
