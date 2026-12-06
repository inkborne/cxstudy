# -*- coding: utf-8 -*-
"""验证多字体投票后的解码准确率。"""

from __future__ import annotations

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
from app.engines.quiz import QuizSolver  # noqa: E402

SAMPLES = [
    ("岺新是睋科峧，有较峪专业峩识的人才能峬的岿请", "创新是高科技，有较强专业知识的人才能做的事请"),
    ("下面岴岹岺新岶岵述中，岻岷个是正确岶?", "下面关于创新的叙述中，哪一个是正确的?"),
    ("创新呈少款人的事，大多款人不需要创新", "创新是少数人的事，大多数人不需要创新"),
    ("创新思雄呈可以培养的", "创新思维是可以培养的"),
]


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]
    qs = [t for t in TaskRepo.list_for_course(c["id"]) if t["task_type"] == "quiz"]
    print(f"quiz 任务 {len(qs)} 个")
    if not qs:
        return 1
    t = qs[0]
    print(f"用「{t['title']}」的作业页取字体")

    solver = QuizSolver(s, a["id"])
    entry = solver._entry_from_browser(c, t)
    print("入口:", entry)
    if not entry:
        return 1
    page = solver._fetch_work_page(c, t, entry)
    print(f"作业页 {len(page)} 字节")

    t0 = time.time()
    mapping = build_map(extract_font(page), account_id=a["id"])
    cost = time.time() - t0
    print(f"映射 {len(mapping)} 条，耗时 {cost:.1f}s\n")

    ok = 0
    for raw, want in SAMPLES:
        got = decode(raw, mapping)
        hit = got == want
        ok += hit
        print(f"{'✅' if hit else '❌'} 原文: {raw}")
        print(f"   还原: {got}")
        if not hit:
            print(f"   期望: {want}")
        print()
    print(f"完全正确 {ok}/{len(SAMPLES)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
