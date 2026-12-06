# -*- coding: utf-8 -*-
"""试几种学习通拉题目的接口，看哪个能返回题目 JSON。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core import db  # noqa: E402

db.init_db()

from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

MON = "https://mooc1.chaoxing.com/mooc-ans"
CANDIDATES = [
    ("selectWorkQuestionYiPiYue",
     {"workId": "{wid}", "courseId": "{cid}", "classId": "{clz}", "api": "1"}),
    ("selectWorkQuestion",
     {"workId": "{wid}", "courseId": "{cid}", "classId": "{clz}", "api": "1"}),
    ("work/selectWorkQuestionYiPiYue",
     {"workId": "{wid}", "courseId": "{cid}", "classId": "{clz}", "api": "1"}),
    ("work/getWorkQuestion",
     {"workId": "{wid}", "courseId": "{cid}", "classId": "{clz}", "api": "1"}),
]


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]
    qs = [t for t in TaskRepo.list_for_course(c["id"]) if t["task_type"] == "quiz"]
    t = qs[0]
    ex = t["extra"]
    wid = ex.get("workid") or ""
    print(f"测验 = {t['title']}  workid={wid}")
    print(f"courseId={c['course_id']} classId={c['clazz_id']} cpi={ex.get('cpi')}\n")

    ref = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
           f"chapterId={t['knowledge_id']}&courseId={c['course_id']}"
           f"&clazzid={c['clazz_id']}&cpi={ex.get('cpi')}&mooc2=1")

    for path, tpl in CANDIDATES:
        url = f"{MON}/{path}"
        params = {k: v.format(wid=wid, cid=c["course_id"], clz=c["clazz_id"])
                  for k, v in tpl.items()}
        try:
            r = s.client.get(url, params=params, headers={"Referer": ref})
        except Exception as exc:
            print(f"{path:34} -> 异常 {str(exc)[:60]}")
            continue
        body = (r.text or "").strip()
        head = body[:160].replace("\n", " ")
        print(f"{path:34} -> {r.status} len={len(body)}  {head}")
        if body.startswith("{") and len(body) > 500:
            try:
                data = json.loads(body)
            except ValueError:
                continue
            print(f"    JSON keys: {list(data.keys())[:12]}")
            (ROOT / "_quiz_sample.json").write_text(
                json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            print("    -> 已保存 _quiz_sample.json")
            return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
