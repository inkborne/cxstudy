# -*- coding: utf-8 -*-
"""验证 job/document：对「已知已完成」和「刚标记」的 PPT 分别请求，比较响应。"""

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

from app.constants import MOOC1  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]

    docs = [t for t in TaskRepo.list_for_course(c["id"]) if t["task_type"] == "document"]
    # 已知完成：1.2 / 1.3 的 PPT；未完成：2.1 的
    samples = []
    for t in docs:
        kid = str(t["knowledge_id"])
        if kid in ("1238162908", "1238162911"):
            samples.append(("已知完成", t))
        elif kid == "1238162858":
            samples.append(("可能未完成", t))
    if not samples:
        samples = [("样本", docs[0])]

    for tag, t in samples[:5]:
        ex = t.get("extra") or {}
        jobid = str(ex.get("workid") or t.get("job_id") or "")
        jtoken = str(ex.get("jtoken") or "")
        url = f"{MOOC1}/mooc-ans/job/document"
        params = {
            "jobid": jobid, "knowledgeid": str(t["knowledge_id"]),
            "courseid": c["course_id"], "clazzid": c["clazz_id"],
            "jtoken": jtoken, "checkMicroTopic": "true",
            "microTopicId": "undefined", "courseEngineInfo": "false",
            "_dc": int(time.time() * 1000),
        }
        r = s.client.get(url, params=params,
                         headers={"Referer": f"{MOOC1}/ananas/modules/pdf/index.html",
                                  "X-Requested-With": "XMLHttpRequest"})
        print(f"[{tag}] {t['title'][:34]:36} status={t['status']}")
        print(f"    jobid={jobid}  -> HTTP {r.status}  {(r.text or '')[:80]}")
        time.sleep(1.2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
