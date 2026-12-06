# -*- coding: utf-8 -*-
"""核对：本地标 100% 的课，学习通服务端到底认不认。

    set CX_DATA_DIR=dist\\data
    python tools/verify_done.py <课程名关键字>
"""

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

from app.constants import MOOC2_ANS  # noqa: E402
from app.core.repo import AccountRepo, ChapterRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


def main() -> int:
    keyword = sys.argv[1] if len(sys.argv) > 1 else ""
    acc = AccountRepo.list_all()[0]
    session = AccountSession(acc)
    api = session.api
    courses = CourseRepo.list_for_account(acc["id"])
    matched = [c for c in courses if keyword and keyword in c["name"]]
    if not matched:
        print("no course", keyword, "| have:", [c["name"] for c in courses[:8]])
        return 1
    course = matched[0]
    print(f"course={course['name']} id={course['id']} "
          f"course_id={course['course_id']} clazz={course['clazz_id']}")

    # 1) 本地状态
    tasks = TaskRepo.list_for_course(course["id"])
    from collections import Counter

    print("local tasks:", Counter(t["status"] for t in tasks))
    chapters = ChapterRepo.list_for_course(course["id"])
    print("local chapters:", len(chapters))

    # 2) 服务端章节页里的完成标记
    res = api.client.get(
        f"{MOOC2_ANS}/mooc2-ans/mycourse/studentcourse",
        params={"courseid": course["course_id"], "clazzid": course["clazz_id"],
                "personid": api.user_id()},
    )
    html = res.text or ""
    print(f"server page: status={res.status} len={len(html)}")

    # 所有 id="cur<kid>" 元素，看它们的 class 里有没有完成相关的词
    items = re.findall(r'<div class="([^"]*)"\s+id="cur(\d+)"', html)
    print(f"chapter_item with id=cur: {len(items)}")
    from collections import Counter as C2

    print("class counter:", C2(cls for cls, _kid in items).most_common(8))

    # 关键词统计
    for kw in ("jobFinish", "job-finish", "finished", "icon-finish", "已完成",
               "icon_complete", "ans-job-finished", "statusIcon"):
        print(f"  {kw}: {html.count(kw)}")

    # 抽一个本地 done 的知识点，看它在页面里的样子
    done_ids = [t["knowledge_id"] for t in tasks if t["status"] == "done" and t["knowledge_id"]]
    if done_ids:
        kid = done_ids[0]
        idx = html.find(f'id="cur{kid}"')
        print(f"\n--- local done kid={kid} at {idx} ---")
        if idx > 0:
            seg = html[max(0, idx - 500): idx + 900]
            print(re.sub(r"\s+", " ", seg))
        else:
            print("not found in server page")
    return 0


if __name__ == "__main__":
    sys.exit(main())
