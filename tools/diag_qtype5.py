# -*- coding: utf-8 -*-
"""查「模块二测验」里题型 5 的 DOM 结构和答案格式。"""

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
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]
    t = [x for x in TaskRepo.list_for_course(c["id"])
         if "模块二 测验" in (x.get("title") or "") or "模块二测验" in (x.get("title") or "")]
    if not t:
        print("没找到模块二测验")
        return 1
    task = t[0]
    print(f"测验: {task['title']}  kid={task['knowledge_id']}")
    solver = QuizSolver(s, a["id"])
    entry = solver._entry_from_browser(c, task)
    page = solver._fetch_work_page(c, task, entry)
    (ROOT / "_work_mod2.html").write_text(page, encoding="utf-8")
    print(f"作业页 {len(page)} 字节\n")

    # 找所有 qtype 值
    types = re.findall(r'qtype="(\d+)"', page)
    from collections import Counter
    print("qtype 分布:", dict(Counter(types)))

    # 找题型 5 的题目块
    for m in re.finditer(r'<div class="singleQuesId" id="question(\d+)"[^>]*>', page):
        start = m.start()
        seg = page[start:start + 2600]
        if 'qtype="5"' not in seg:
            continue
        qid = m.group(1)
        print(f"\n=== qid={qid} 题型5 结构 ===")
        # 题干
        mt = re.search(r'fontLabel[^>]*>(.*?)</div>\s*</div>', seg, re.S)
        if mt:
            print("题干:", re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", mt.group(1)))[:110])
        # 输入框
        for im in re.finditer(r'<input[^>]+>', seg):
            tag = im.group(0)
            if any(k in tag for k in ("answer", "tiankong", "blank")):
                print("  input:", tag[:190])
        for im in re.finditer(r'<textarea[^>]*>', seg):
            print("  textarea:", im.group(0)[:190])
        # 该题的写法：学习通填空题通常是多个 input name=answer{qid}{序号}
        names = re.findall(r'name="(answer\w*)"', seg)
        print("  answer 相关 name:", names[:8])
        break
    return 0


if __name__ == "__main__":
    sys.exit(main())
