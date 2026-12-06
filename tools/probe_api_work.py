# -*- coding: utf-8 -*-
"""不走浏览器，直接用 attachment 的 enc 调 api/work 拿作业页（验证可行性）。"""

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

from app.constants import MOOC1  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]
    kid = "1238162863"
    cards = s.api.get_cards(c["course_id"], c["clazz_id"], kid, num=0)
    works = [t for t in (cards.get("tasks") or []) if t.get("task_type") == "quiz"]
    print(f"该章节 {len(works)} 个作业\n")

    for t in works:
        ex = t.get("extra") or {}
        jobid = str(ex.get("workid") or "")
        enc = str(t.get("enc") or "") or str(ex.get("enc") or "")
        print(f"=== {t['title']} ===")
        print(f"  jobid={jobid}")
        print(f"  enc={enc!r}")
        if not jobid:
            continue
        # 方案 A：api/work（needRedirect）
        url = f"{MOOC1}/mooc-ans/api/work"
        params = {
            "api": "1", "workId": jobid, "jobid": f"work-{jobid}",
            "originJobId": f"work-{jobid}", "needRedirect": "true",
            "skipHeader": "true", "knowledgeid": kid, "cpi": ex.get("cpi") or "",
            "ut": "s", "clazzId": c["clazz_id"], "type": "", "enc": enc,
            "mooc2": "1", "courseid": c["course_id"],
        }
        r = s.client.get(url, params=params,
                         headers={"Referer": "https://mooc1.chaoxing.com/ananas/modules/work/index.html"})
        final = getattr(r, "url", "") or ""
        print(f"  api/work -> {r.status}  len={len(r.text)}  final={final[:110]}")

        # 从最终 URL 取 workId/answerId
        ids = {}
        for key in ("workId", "workAnswerId", "enc"):
            m = re.search(rf"[?&]{key}=([^&]+)", final)
            if m:
                ids[key] = m.group(1)
        print(f"  最终参数: {ids}")

        # 方案 B：直接 doHomeWorkNew
        if ids.get("workId"):
            params2 = {
                "courseId": c["course_id"], "workAnswerId": ids.get("workAnswerId", ""),
                "workId": ids["workId"], "api": "1", "knowledgeid": kid,
                "classId": c["clazz_id"], "oldWorkId": jobid,
                "jobid": f"work-{jobid}", "type": "", "isphone": "false",
                "submit": "false", "enc": ids.get("enc", ""),
                "cpi": ex.get("cpi") or "", "mooc2": "1", "skipHeader": "true",
                "originJobId": f"work-{jobid}", "fromType": "", "wMicroNodeId": "0",
            }
            r2 = s.client.get(f"{MOOC1}/mooc-ans/work/doHomeWorkNew", params=params2,
                              headers={"Referer": "https://mooc1.chaoxing.com/ananas/modules/work/index.html"})
            body = r2.text or ""
            n_q = len(set(re.findall(r'name="answer(\d+)"', body)))
            n_block = len(re.findall(r'class="singleQuesId"', body))
            print(f"  doHomeWorkNew -> {r2.status}  len={len(body)}  "
                  f"题块={n_block} answer域={n_q}")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
