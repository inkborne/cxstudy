# -*- coding: utf-8 -*-
"""查 cards 页面里作业卡片的 DOM，找出怎么点开第二个作业。"""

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

from app.constants import MOOC1  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]
    url = f"{MOOC1}/mooc-ans/knowledge/cards"
    params = {
        "clazzid": c["clazz_id"], "courseid": c["course_id"], "knowledgeid": "1238162863",
        "num": "0", "ut": "s", "cpi": "509090398", "v": "2025-0424-1038-3",
        "mooc2": "1", "isMicroCourse": "false", "editorPreview": "0",
    }
    r = s.client.get(url, params=params)
    h = r.text
    (ROOT / "_cards22.html").write_text(h, encoding="utf-8")
    print(f"HTTP {r.status}  {len(h)} 字节 -> _cards22.html\n")

    print("=== 找 work 模块的渲染入口 ===")
    for pat in (r"jobid", r"workid", r"data-jobid", r"module\W*work",
                r"insertwork", r"worktype", r"jobNode"):
        n = len(re.findall(pat, h))
        if n:
            print(f"  {pat!r}: {n} 次")

    print("\n=== 含 jobid 的片段（前 3 个）===")
    for i, m in enumerate(re.finditer(r"jobid", h)):
        if i >= 3:
            break
        seg = re.sub(r"\s+", " ", h[max(0, m.start() - 220):m.start() + 320])
        print(f"--- @{m.start()} ---")
        print(seg[:520])
        print()

    # 找 attachment 渲染模板
    print("=== attachment 相关 class ===")
    for pat in (r'class="[^"]*job[^"]*"', r'class="[^"]*attach[^"]*"',
                r'class="[^"]*cell[^"]*"', r'jobUnfinishCount', r'onclick="[^"]*work'):
        found = re.findall(pat, h)
        if found:
            print(f"  {pat!r}: {len(found)} 个, 例: {found[:4]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
