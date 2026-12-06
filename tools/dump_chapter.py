# -*- coding: utf-8 -*-
"""抓课程章节页并分析结构（定位 chapter/knowledge 的解析锚点）。

    python tools/dump_chapter.py <course_id> <clazz_id> [输出目录]
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.core.repo import AccountRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

KEYWORDS = ["chapterId", "chapterid", "knowledgeId", "knowledgeid", 'id="cur',
            "posCatalog", "chapter_unit", "toOld", "studentstudy"]


def main() -> int:
    from app.core.repo import CourseRepo

    accounts = AccountRepo.list_all()
    if not accounts:
        print("no account in db, run tools/probe_full_login.py first")
        return 1
    courses = CourseRepo.list_for_account(accounts[0]["id"])
    if len(sys.argv) >= 3:
        course_id, clazz_id = sys.argv[1], sys.argv[2]
    elif courses:
        course_id, clazz_id = courses[0]["course_id"], courses[0]["clazz_id"]
        print(f"using course: {courses[0]['name']} ({course_id}/{clazz_id})")
    else:
        print("no course in db")
        return 1
    out_dir = Path(sys.argv[3]) if len(sys.argv) > 3 else Path(tempfile.mkdtemp(prefix="cxhtml_"))
    out_dir.mkdir(parents=True, exist_ok=True)

    rec = AccountRepo.list_all()[0]
    session = AccountSession(rec)
    api = session.api
    person = api.user_id()
    print(f"person={person} fid={api.fid()}")

    targets = {
        "studentcourse": (
            "https://mooc1.chaoxing.com/mycourse/studentcourse",
            {"courseId": course_id, "clazzid": clazz_id, "personId": person, "ut": "s"},
        ),
        "studentcourse_mooc2": (
            "https://mooc2-ans.chaoxing.com/mooc2-ans/mycourse/studentcourse",
            {"courseid": course_id, "clazzid": clazz_id, "personid": person},
        ),
        "cards": (
            "https://mooc1.chaoxing.com/mooc-ans/knowledge/cards",
            {"clazzid": clazz_id, "courseid": course_id, "knowledgeid": "0", "num": "0",
             "ut": "s", "isPhone": "0", "control": "true"},
        ),
    }

    for name, (url, params) in targets.items():
        res = api.client.get(url, params=params)
        body = res.text or ""
        path = out_dir / f"{name}.html"
        path.write_text(body, encoding="utf-8", errors="ignore")
        print(f"\n=== {name}: status={res.status} url={res.url} len={len(body)} -> {path}")
        for kw in KEYWORDS:
            n = body.count(kw)
            if n:
                idx = body.find(kw)
                snippet = re.sub(r"\s+", " ", body[max(0, idx - 120): idx + 160])
                print(f"  [{kw}] x{n}  …{snippet}…")

    # 试着用学习通的章节 API（部分课程会返回 JSON）
    api_url = "https://mooc1.chaoxing.com/mooc-ans/knowledge/cards"
    print("\nhint: 若 studentcourse 是空壳页面，说明章节数据由前端异步拉取，"
          "需要改用 knowledge/cards 或 gas 接口。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
