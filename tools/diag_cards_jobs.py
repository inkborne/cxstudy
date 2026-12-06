# -*- coding: utf-8 -*-
"""数 2.2 章节 cards 页面里有几个作业 iframe，各自 jobid 是什么。"""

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


def main() -> int:
    kid = sys.argv[1] if len(sys.argv) > 1 else "1238162863"
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]

    url = f"{MOOC1}/mooc-ans/knowledge/cards"
    params = {
        "clazzid": c["clazz_id"], "courseid": c["course_id"], "knowledgeid": kid,
        "num": "0", "ut": "s", "cpi": "509090398", "v": "2025-0424-1038-3",
        "mooc2": "1", "isMicroCourse": "false", "editorPreview": "0",
    }
    r = s.client.get(url, params=params)
    h = r.text
    print(f"HTTP {r.status}  {len(h)} 字节\n")

    print(f"api/work 出现次数: {h.count('api/work')}")
    for m in re.finditer(r"api/work[^\"'\s>]{0,200}", h):
        print("  ", m.group(0)[:180])

    print(f"\ndoHomeWorkNew 次数: {h.count('doHomeWorkNew')}")

    print("\n该章节在 DB 里的作业:")
    for t in TaskRepo.list_for_course(c["id"]):
        if t["task_type"] == "quiz" and str(t["knowledge_id"]) == kid:
            ex = t.get("extra") or {}
            print(f"  {t['title'][:22]:24} workid={ex.get('workid')} status={t['status']}")

    # attachments 里几个 work
    try:
        cards = s.api.get_cards(c["course_id"], c["clazz_id"], kid, num=0)
        works = [t for t in (cards.get("tasks") or []) if t.get("task_type") == "quiz"]
        print(f"\nget_cards 返回的作业 {len(works)} 个:")
        for t in works:
            print(f"  {t['title'][:22]:24} job_id={t.get('job_id')} filed={t.get('filed')}")
    except Exception as exc:
        print("get_cards 失败:", exc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
