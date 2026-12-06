# -*- coding: utf-8 -*-
"""用权威字段核对章节完成状态：cards 的 defaults.isFiled / '已完成' 文案。"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.constants import MOOC1, MOOC2_ANS  # noqa: E402
from app.core.repo import AccountRepo, ChapterRepo, CourseRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402
from app.engines.chaoxing_api import ChaoxingAPI  # noqa: E402


def main() -> int:
    keyword = sys.argv[1] if len(sys.argv) > 1 else "可编程"
    acc = AccountRepo.list_all()[0]
    session = AccountSession(acc)
    api = session.api
    courses = CourseRepo.list_for_account(acc["id"])
    course = [c for c in courses if keyword in c["name"]][0]
    print(f"course={course['name']}")

    chapters = ChapterRepo.list_for_course(course["id"])
    for ch in chapters[:3]:
        kid = ch["knowledge_id"] or ch["chapter_id"]
        res = api.client.get(f"{MOOC1}/mooc-ans/knowledge/cards", params={
            "clazzid": course["clazz_id"], "courseid": course["course_id"],
            "knowledgeid": kid, "num": 0, "ut": "s", "cpi": course.get("cpi") or "",
            "mooc2": "1", "isMicroCourse": "false", "editorPreview": "0"})
        marg = ChaoxingAPI.extract_marg(res.text or "") or {}
        defaults = marg.get("defaults") or {}
        print(f"\n[{ch['name'][:30]}] kid={kid}")
        print("  defaults.isFiled =", defaults.get("isFiled"),
              "| state =", defaults.get("state"),
              "| isErya =", marg.get("isErya"))
        for att in (marg.get("attachments") or [])[:2]:
            prop = att.get("property") or {}
            flags = {k: prop.get(k) for k in
                     ("isPassed", "ispassed", "isDone", "finished", "job")
                     if prop.get(k) is not None}
            print(f"  att type={att.get('type')} name={str(prop.get('name'))[:26]!r} "
                  f"flags={flags}")

    # 页面里 "已完成" 的上下文
    res = api.client.get(
        f"{MOOC2_ANS}/mooc2-ans/mycourse/studentcourse",
        params={"courseid": course["course_id"], "clazzid": course["clazz_id"],
                "personid": api.user_id()},
    )
    html = res.text or ""
    for kw in ("已完成", "任务点"):
        for m in list(re.finditer(kw, html))[:3]:
            i = m.start()
            print(f"\n[{kw}] …{re.sub(chr(10), ' ', html[max(0, i - 160):i + 60])}…")
    return 0


if __name__ == "__main__":
    sys.exit(main())
