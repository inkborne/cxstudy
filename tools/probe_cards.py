# -*- coding: utf-8 -*-
"""探测某门课的章节树与 cards 任务点结构（校准解析用）。

    python tools/probe_cards.py [course_index]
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

from app.constants import API  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


def main() -> int:
    idx = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    acc = AccountRepo.list_all()[0]
    courses = CourseRepo.list_for_account(acc["id"])
    course = courses[idx]
    session = AccountSession(acc)
    api = session.api
    print(f"course: {course['name']} course_id={course['course_id']} "
          f"clazz={course['clazz_id']} cpi={course.get('cpi')}")

    nodes = api.get_chapter_tree(course["course_id"], course["clazz_id"], course.get("cpi") or "")
    print(f"[1] knowledge nodes: {len(nodes)}")
    for n in nodes[:6]:
        print(f"    idx={n['idx']} kid={n['knowledge_id']} name={n['name'][:60]}")

    if not nodes:
        return 1
    for node in nodes[:4]:
        cards = api.get_cards(course["course_id"], course["clazz_id"],
                              node["knowledge_id"], num=node["idx"],
                              cpi=course.get("cpi") or "")
        print(f"\n[2] {node['name'][:50]} -> ok={cards.get('ok')} "
              f"err={cards.get('error', '')} tasks={len(cards.get('tasks', []))}")
        for t in cards.get("tasks", []):
            ex = t["extra"]
            print(f"    [{t['task_type']}] {t['title'][:36]!r} dur={t['duration']} "
                  f"obj={t['object_id'][:20]} job={t['job_id']} "
                  f"module={ex.get('module')} enc={t['enc'][:8]} "
                  f"otherinfo={ex.get('otherinfo')} jtoken={ex.get('jtoken', '')[:8]} "
                  f"cardid={ex.get('cardid')} report={ex.get('report_interval')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
