# -*- coding: utf-8 -*-
"""检查指定课程的章节页返回了什么（定位「章节 0」）。"""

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
from app.core.repo import AccountRepo, CourseRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


def main() -> int:
    ids = [int(x) for x in sys.argv[1:]] or [3, 31]
    acc = AccountRepo.list_all()[0]
    session = AccountSession(acc)
    api = session.api
    for cid in ids:
        course = CourseRepo.get(cid)
        if not course:
            continue
        res = api.client.get(
            f"{MOOC2_ANS}/mooc2-ans/mycourse/studentcourse",
            params={"courseid": course["course_id"], "clazzid": course["clazz_id"],
                    "personid": api.user_id()},
        )
        body = res.text or ""
        print(f"\n=== id={cid} {course['name']}")
        print(f"  status={res.status} len={len(body)} url={res.url[:120]}")
        print(f"  chapter_item x{body.count('chapter_item')} "
              f"cur x{body.count('id=\"cur')} "
              f"chapter_unit x{body.count('chapter_unit')}")
        nodes = api.parse_chapter_html(body)
        print(f"  parsed nodes: {len(nodes)}")
        if not nodes:
            # 看看是不是"暂无章节"之类的提示
            for kw in ("暂无", "没有章节", "未发布", "已结束", "无权", "学习期限"):
                if kw in body:
                    i = body.find(kw)
                    print(f"  hint[{kw}]: {re.sub(chr(10), ' ', body[max(0, i - 80):i + 120])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
