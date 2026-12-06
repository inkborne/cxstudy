# -*- coding: utf-8 -*-
"""用抓包里的真实参数拉作业页，解析 token / totalQuestionNum / 题目 id。

抓包关键：
  POST work/addStudentWorkNewWeb
    URL: token=bda4f484…&totalQuestionNum=e0fd4ae1…&workid=55636689
    答案格式：
      单选 answer{id}=C          answertype{id}=0
      判断 answer{id}=false/true answertype{id}=3
      简答 answer{id}=<p>文本</p> answertype{id}=4
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core import db  # noqa: E402

db.init_db()

from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

MON = "https://mooc1.chaoxing.com/mooc-ans"


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]
    t = [x for x in TaskRepo.list_for_course(c["id"]) if x["task_type"] == "quiz"][0]
    ex = t["extra"]
    print(f"测验={t['title']}  cards workid={ex.get('workid')}")

    # 抓包里的真实值
    REAL_WORK_ID = "55636689"
    REAL_ANS_ID = "56813996"
    ENC = "5a3451ab4cfa76d33afabcc1451365d1"

    url = f"{MON}/work/doHomeWorkNew"
    params = {
        "courseId": c["course_id"], "workAnswerId": REAL_ANS_ID, "workId": REAL_WORK_ID,
        "api": "1", "knowledgeid": t["knowledge_id"], "classId": c["clazz_id"],
        "oldWorkId": ex.get("workid"), "jobid": f"work-{ex.get('workid')}",
        "type": "", "isphone": "false", "submit": "false", "enc": ENC,
        "cpi": ex.get("cpi") or "", "mooc2": "1", "skipHeader": "true",
        "originJobId": f"work-{ex.get('workid')}", "fromType": "", "wMicroNodeId": "0",
    }
    r = s.client.get(url, params=params,
                     headers={"Referer": "https://mooc1.chaoxing.com/ananas/modules/work/index.html"})
    h = r.text or ""
    print(f"\ndoHomeWorkNew -> {r.status} len={len(h)}")
    (ROOT / "_workpage.html").write_text(h, encoding="utf-8", errors="ignore")

    if len(h) < 500:
        print(h[:400])
        return 1

    # 解析关键隐藏字段
    for key in ("token", "totalQuestionNum", "workAnswerId", "workId", "enc_work",
                "fullScore", "answerwqbid"):
        m = re.search(rf'name=["\']{key}["\'][^>]*value=["\']([^"\']*)["\']', h)
        if not m:
            m = re.search(rf'{key}\s*[:=]\s*["\']([^"\']+)["\']', h)
        print(f"  {key:18} = {m.group(1) if m else '(未找到)'}")

    # 题目 id
    ids = re.findall(r'name="answer(\d+)"', h)
    types = dict(re.findall(r'name="answertype(\d+)"[^>]*value="(\d+)"', h))
    print(f"\n题目 {len(set(ids))} 道: {sorted(set(ids))[:10]}")
    for qid in sorted(set(ids))[:10]:
        print(f"  qid={qid} type={types.get(qid)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
