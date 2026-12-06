# -*- coding: utf-8 -*-
"""直接调 /mooc-ans/job/document，看能不能把 PPT 标记完成。"""

from __future__ import annotations

import json
import re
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

    docs = [t for t in TaskRepo.list_for_course(c["id"], pending_only=True)
            if t["task_type"] == "document"]
    if not docs:
        print("没有待完成文档")
        return 0
    t = docs[0]
    ex = t.get("extra") or {}
    kid = str(t["knowledge_id"])
    jobid = str(ex.get("workid") or t.get("job_id") or "")
    jtoken = str(ex.get("jtoken") or "")
    print(f"文档: {t['title']}")
    print(f"  jobid={jobid}  jtoken={jtoken!r}")

    # 从 get_cards 拿最准的 jtoken
    try:
        cards = s.api.get_cards(c["course_id"], c["clazz_id"], kid, num=0)
        for x in (cards.get("tasks") or []):
            if x.get("task_type") == "document" and str(x.get("job_id")) == jobid:
                jtoken = str((x.get("extra") or {}).get("jtoken") or jtoken)
                print(f"  get_cards 的 jtoken={jtoken!r}")
    except Exception as exc:
        print("  get_cards 失败:", exc)

    prog0 = s.api.get_server_progress(c["course_id"], c["clazz_id"])
    pend0 = (prog0.get("pending_by_kid") or {}).get(kid)
    print(f"\n开始前: 进度 {prog0.get('done')}/{prog0.get('total')}  本章未完成={pend0!r}\n")

    url = f"{MOOC1}/mooc-ans/job/document"
    params = {
        "jobid": jobid, "knowledgeid": kid,
        "courseid": c["course_id"], "clazzid": c["clazz_id"],
        "jtoken": jtoken, "checkMicroTopic": "true",
        "microTopicId": "undefined", "courseEngineInfo": "false",
        "_dc": int(time.time() * 1000),
    }
    r = s.client.get(url, params=params,
                     headers={"Referer": f"{MOOC1}/ananas/modules/pdf/index.html",
                              "X-Requested-With": "XMLHttpRequest"})
    print(f"job/document -> HTTP {r.status}  {len(r.text)} 字节")
    print(f"  响应: {(r.text or '')[:400]}\n")

    time.sleep(5)
    prog1 = s.api.get_server_progress(c["course_id"], c["clazz_id"])
    pend1 = (prog1.get("pending_by_kid") or {}).get(kid)
    print(f"结束后: 进度 {prog1.get('done')}/{prog1.get('total')}  本章未完成={pend1!r}")
    if isinstance(pend0, int) and isinstance(pend1, int):
        print(f"  变化: {pend0} -> {pend1}  {'✓ 完成' if pend1 < pend0 else '✗ 没记账'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
