# -*- coding: utf-8 -*-
"""在 cards HTML 里找作业页需要的 enc / utenc。"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core import db  # noqa: E402

db.init_db()

from app.constants import API  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]
    qs = [t for t in TaskRepo.list_for_course(c["id"]) if t["task_type"] == "quiz"]
    t = qs[0]
    ex = t["extra"]
    print(f"测验={t['title']} kid={t['knowledge_id']}")

    r = s.client.get("https://mooc1.chaoxing.com/mooc-ans/knowledge/cards", params={
        "clazzid": c["clazz_id"], "courseid": c["course_id"],
        "knowledgeid": t["knowledge_id"], "num": "0", "ut": "s",
        "cpi": ex.get("cpi") or "", "v": "2025-0424-1038-3", "mooc2": "1",
        "isMicroCourse": "false", "editorPreview": "0",
    }, headers={"Referer": f"https://mooc1.chaoxing.com/mycourse/studentstudy?chapterId={t['knowledge_id']}"})
    h = r.text or ""
    print(f"cards -> {r.status} len={len(h)}")

    for key in ("utenc", "workEnc", "defenc", "ktoken", "workid", "enc"):
        hits = [m.start() for m in re.finditer(key, h)]
        print(f"  {key}: {len(hits)} 次")

    # 找 utenc 的值
    for m in re.finditer(r'utenc["\']?\s*[:=]\s*["\']?([0-9a-f]{32})', h):
        print("  utenc =", m.group(1))
        break
    # 找 work 相关的 property
    m = re.search(r'\{[^{}]*"workid"\s*:\s*"[^"]+"[^{}]*\}', h)
    if m:
        print("\n  work attachment:", m.group(0)[:400])

    (ROOT / "_cards_work.html").write_text(h, encoding="utf-8", errors="ignore")
    print("已存 _cards_work.html")
    return 0


if __name__ == "__main__":
    sys.exit(main())
