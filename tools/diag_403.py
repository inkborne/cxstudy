# -*- coding: utf-8 -*-
"""查「2.2测试更新」这个作业为什么 403：是真未发布，还是 workId/enc 取错了。"""

from __future__ import annotations

import json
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
from app.engines.quiz import QuizSolver  # noqa: E402


def main() -> int:
    kw = sys.argv[1] if len(sys.argv) > 1 else "2.2测试更新"
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]
    t = [x for x in TaskRepo.list_for_course(c["id"]) if kw in (x.get("title") or "")]
    if not t:
        print(f"没找到「{kw}」")
        return 1
    task = t[0]
    ex = task.get("extra") or {}
    print(f"任务: {task['title']}  kid={task['knowledge_id']}")
    print(f"  workid={ex.get('workid')}  jobid={task.get('job_id')}")

    solver = QuizSolver(s, a["id"])
    entry = solver._entry_from_browser(c, task)
    print(f"\n浏览器拿到的入口: {entry}")

    # 直接看 api/work 返回什么（它会 302 到 doHomeWorkNew 或给出错误）
    enc = s.api.get_chapter_enc(c["course_id"], c["clazz_id"], str(task["knowledge_id"]))
    api_url = f"{MOOC1}/mooc-ans/api/work"
    params = {
        "api": "1", "workId": ex.get("workid"),
        "jobid": f"work-{ex.get('workid')}",
        "originJobId": f"work-{ex.get('workid')}",
        "needRedirect": "true", "skipHeader": "true",
        "knowledgeid": str(task["knowledge_id"]), "cpi": ex.get("cpi") or "",
        "ut": "s", "clazzId": c["clazz_id"], "type": "", "enc": enc,
        "mooc2": "1", "courseid": c["course_id"],
    }
    r = s.client.get(api_url, params=params,
                     headers={"Referer": "https://mooc1.chaoxing.com/ananas/modules/work/index.html"})
    print(f"\napi/work -> HTTP {r.status}  最终URL={getattr(r,'url','')[:120]}")
    body = r.text or ""
    print(f"  长度 {len(body)}")
    # 找错误提示
    for kw2 in ("已截止", "不存在", "未发布", "没有权限", "无权", "作业已", "403", "参数"):
        if kw2 in body:
            print(f"  正文含「{kw2}」")
    import re

    txt = re.sub(r"<[^>]+>", " ", body)
    txt = re.sub(r"\s+", " ", txt).strip()
    print("  正文前 200:", txt[:200])

    # 再试 doHomeWorkNew（带浏览器给的 entry）
    if entry.get("workId"):
        page = solver._fetch_work_page(c, task, entry)
        head = (page or "")[:60].replace("\n", " ")
        print(f"\ndoHomeWorkNew -> {len(page or '')} 字节  开头={head!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
