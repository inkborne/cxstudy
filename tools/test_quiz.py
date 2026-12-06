# -*- coding: utf-8 -*-
"""答题链路验证（不发提交）：拉题 → 字体解码 → 解析 → AI 作答。

    set CX_DATA_DIR=dist\\data
    python tools/test_quiz.py [chapter_ref]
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
from app.engines.quiz import QuizSolver, TYPE_NAMES  # noqa: E402


def main() -> int:
    want_kid = sys.argv[1] if len(sys.argv) > 1 else ""
    bus.on(EV_LOG, lambda p: print(f"   [{p['level']}] {p['module']}: {p['message'][:170]}",
                                   flush=True))

    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]
    qs = [t for t in TaskRepo.list_for_course(c["id"]) if t["task_type"] == "quiz"]
    if want_kid:
        scoped = [t for t in qs if str(t.get("knowledge_id")) == want_kid]
        if scoped:
            qs = scoped
    t = qs[0]
    print(f"测验 = {t['title']}  kid={t['knowledge_id']}  chapter_ref={t.get('chapter_ref')}\n")

    solver = QuizSolver(s, a["id"])
    entry = solver._entry_from_browser(c, t)
    if not entry:
        print("拿不到作业入口")
        return 1
    print("入口:", entry)

    page = solver._fetch_work_page(c, t, entry)
    if not page:
        print("作业页拉取失败")
        return 1
    print(f"作业页 {len(page)} 字节")

    from app.engines.fontdecode import build_map, extract_font

    mapping = build_map(extract_font(page), account_id=a["id"])
    print(f"字体映射 {len(mapping)} 条")

    questions = solver._parse_questions(page, mapping)
    print(f"\n解析到 {len(questions)} 道题：")
    for i, q in enumerate(questions, 1):
        print(f"\n--- 第 {i} 题 [{TYPE_NAMES.get(q['type'], q['type'])}] qid={q['qid']} ---")
        print("  题干:", q["stem"][:160])
        for letter, body in sorted(q["options"].items()):
            print(f"    {letter}. {body[:70]}")

    answers = solver._solve_with_ai(questions)
    print(f"\n=== AI 答案（{len(answers)} 条）===")
    for i, q in enumerate(questions, 1):
        ans = answers.get(q["qid"], "(无)")
        print(f"  第 {i} 题 -> {ans}")

    (ROOT / "_quiz_result.json").write_text(
        json.dumps({"entry": entry, "questions": questions, "answers": answers},
                   ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n结果已存 _quiz_result.json（未提交）")
    return 0


if __name__ == "__main__":
    sys.exit(main())

