# -*- coding: utf-8 -*-
"""查 2.2 章节各张 cards 里出现哪些 jobid（找出两个作业分别在哪张卡）。"""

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
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

JOB1 = "484427d4db3d4bf1af38f61913cf18c0"   # 任务1.2
JOB2 = "f29e584e3b624efcb999ff75df17005d"   # 2.2测试更新


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]

    url = f"{MOOC1}/mooc-ans/knowledge/cards"
    for num in ("0", "1", "2", "3"):
        params = {
            "clazzid": c["clazz_id"], "courseid": c["course_id"],
            "knowledgeid": "1238162863", "num": num, "ut": "s",
            "cpi": "509090398", "v": "2025-0424-1038-3",
            "mooc2": "1", "isMicroCourse": "false", "editorPreview": "0",
        }
        h = s.client.get(url, params=params).text
        n_mod = len(re.findall(r"ans-module", h))
        has1 = JOB1 in h
        has2 = JOB2 in h
        print(f"num={num}  {len(h):6} 字节  ans-module={n_mod:2}  "
              f"任务1.2={has1}  2.2测试更新={has2}")
        if has2:
            i = h.find(JOB2)
            seg = re.sub(r"\s+", " ", h[max(0, i - 300):i + 200])
            print("    含 2.2测试更新的片段:")
            print("   ", seg[:460])
        print()

    print("DB 里该章节两个作业的 workid:")
    for t in TaskRepo.list_for_course(c["id"]):
        if t["task_type"] == "quiz" and str(t["knowledge_id"]) == "1238162863":
            ex = t.get("extra") or {}
            print(f"  {t['title'][:16]:18} {ex.get('workid')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
