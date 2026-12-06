# -*- coding: utf-8 -*-
"""对一个**未完成**的 PPT（3.7 钻床钻孔）验证 job/document 是否真能标记。

判断方法：连续调两次。
  第一次若返回「未完成/考核点未达成」→ 之后变「已经完成」= 接口真的在标记
  两次都一样「已经完成」→ 说明它早就完成了，接口幂等但看不出效果
"""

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

KID = "1238162900"     # 3.7 任务7 钻床钻孔PLC控制


def hit(s, c, jobid: str, jtoken: str) -> str:
    url = f"{MOOC1}/mooc-ans/job/document"
    params = {
        "jobid": jobid, "knowledgeid": KID,
        "courseid": c["course_id"], "clazzid": c["clazz_id"],
        "jtoken": jtoken, "checkMicroTopic": "true",
        "microTopicId": "undefined", "courseEngineInfo": "false",
        "_dc": int(time.time() * 1000),
    }
    r = s.client.get(url, params=params,
                     headers={"Referer": f"{MOOC1}/ananas/modules/pdf/index.html",
                              "X-Requested-With": "XMLHttpRequest"})
    return f"HTTP {r.status}  {(r.text or '').strip()[:120]}"


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]

    docs = [t for t in TaskRepo.list_for_course(c["id"])
            if t["task_type"] == "document" and str(t["knowledge_id"]) == KID]
    if not docs:
        print("3.7 没有 document")
        return 1
    t = docs[0]
    ex = t.get("extra") or {}
    jobid = str(ex.get("workid") or t.get("job_id") or "")
    jtoken = str(ex.get("jtoken") or "")
    print(f"文档: {t['title']}  本地状态={t['status']}")
    print(f"  jobid={jobid}  jtoken={jtoken}\n")

    print("第 1 次:", hit(s, c, jobid, jtoken))
    time.sleep(2.5)
    print("第 2 次:", hit(s, c, jobid, jtoken))
    time.sleep(2.5)
    print("第 3 次:", hit(s, c, jobid, jtoken))

    print("\n=== 服务端进度 ===")
    prog = s.api.get_server_progress(c["course_id"], c["clazz_id"])
    print(f"  {prog.get('done')}/{prog.get('total')}")
    print(f"  本 kid 未完成: {(prog.get('pending_by_kid') or {}).get(KID)!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
