# -*- coding: utf-8 -*-
"""按真实抓包的路径拉作业：api/work -> doHomeWorkNew -> 解析题目。

关键点（从抓包得到）：
  cards 里的 workid (d4337f10…) 是 jobid/oldWorkId，
  真实 workId=55636689、workAnswerId=56813996 要经过 api/work 才能拿到。
"""

from __future__ import annotations

import json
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
    qs = [t for t in TaskRepo.list_for_course(c["id"]) if t["task_type"] == "quiz"]
    t = qs[0]
    ex = t["extra"]
    wid = ex["workid"]                      # d4337f10…  (jobid)
    print(f"测验={t['title']}  cards workid={wid}")

    # 1) api/work
    r1 = s.client.get(f"{MON}/api/work", params={
        "api": "1", "workId": wid, "jobid": f"work-{wid}",
        "originJobId": f"work-{wid}", "needRedirect": "true", "skipHeader": "true",
        "knowledgeid": t["knowledge_id"], "ktoken": ex.get("ktoken") or "",
        "cpi": ex.get("cpi") or "", "ut": "s", "clazzId": c["clazz_id"],
        "type": "", "mooc2": "1", "courseid": c["course_id"],
    }, headers={"Referer": "https://mooc1.chaoxing.com/ananas/modules/work/index.html"})
    h1 = r1.text or ""
    print(f"\n[1] api/work -> {r1.status} len={len(h1)}")
    print("    head:", h1[:200].replace("\n", " "))

    work_id = re.search(r"workId=(\d+)", h1)
    ans_id = re.search(r"workAnswerId=(\d+)", h1)
    enc = re.search(r"[?&]enc=([0-9a-f]{32})", h1)
    print(f"    workId={work_id.group(1) if work_id else None} "
          f"workAnswerId={ans_id.group(1) if ans_id else None} "
          f"enc={enc.group(1) if enc else None}")

    if not work_id:
        (ROOT / "_work1.html").write_text(h1, encoding="utf-8", errors="ignore")
        print("    未解析到 workId，原文已存 _work1.html")
        return 0

    wid2 = work_id.group(1)
    aid2 = ans_id.group(1) if ans_id else ""
    enc2 = enc.group(1) if enc else ""

    # 2) doHomeWorkNew —— 题目页
    r2 = s.client.get(f"{MON}/work/doHomeWorkNew", params={
        "courseId": c["course_id"], "workAnswerId": aid2, "workId": wid2, "api": "1",
        "knowledgeid": t["knowledge_id"], "classId": c["clazz_id"],
        "oldWorkId": wid, "jobid": f"work-{wid}", "type": "", "isphone": "false",
        "submit": "false", "enc": enc2, "cpi": ex.get("cpi") or "", "mooc2": "1",
        "skipHeader": "true", "originJobId": f"work-{wid}", "fromType": "",
        "wMicroNodeId": "0",
    }, headers={"Referer": "https://mooc1.chaoxing.com/ananas/modules/work/index.html"})
    h2 = r2.text or ""
    print(f"\n[2] doHomeWorkNew -> {r2.status} len={len(h2)}")
    (ROOT / "_work2.html").write_text(h2, encoding="utf-8", errors="ignore")

    # 3) 数一下题目
    qs_found = re.findall(r'class="TiMu[^"]*"', h2)
    ids = re.findall(r'name="answer(\d+)"', h2)
    print(f"    题干节点 {len(qs_found)} 个，answer 输入 {len(ids)} 个")
    for m in list(re.finditer(r'<div class="Zy_TItle[^"]*"[^>]*>(.{0,120}?)</div>', h2, re.S))[:5]:
        print("    Q:", re.sub(r"<[^>]+>", "", m.group(1)).strip()[:100])
    print(f"\n题目页已存 _work2.html")
    return 0


if __name__ == "__main__":
    sys.exit(main())
