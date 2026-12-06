# -*- coding: utf-8 -*-
"""实测视频进度上报参数是否被服务端接受（playingTime 用小值，不改变实质进度）。

    python tools/test_media_report.py
"""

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

from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


def main() -> int:
    acc = AccountRepo.list_all()[0]
    course = CourseRepo.list_for_account(acc["id"])[0]
    tasks = [t for t in TaskRepo.list_for_course(course["id"]) if t["task_type"] == "video"]
    if not tasks:
        print("no video task")
        return 1
    task = tasks[0]
    extra = task["extra"]
    print("task:", task["title"], "dur=", task["duration"])
    print("  object=", task["object_id"], "job=", task["job_id"])
    print("  otherinfo=", extra.get("otherinfo"), "dtoken=", extra.get("dtoken"))

    session = AccountSession(acc)
    api = session.api
    for play in (0, 1, 30):
        res = api.report_media(
            course_id=course["course_id"], clazz_id=course["clazz_id"],
            knowledge_id=task["knowledge_id"] or "",
            object_id=task["object_id"], job_id=task["job_id"],
            playing_time=play, duration=task["duration"],
            dtoken=extra.get("dtoken", ""), clipid=extra.get("clipid") or "0",
            other_info=extra.get("otherinfo") or "nodeId_",
            userid=extra.get("userid") or api.user_id(),
            cpi=extra.get("cpi") or course.get("cpi") or "",
        )
        print(f"\n[playingTime={play}] status={res.status} ok={res.ok} err={res.error}")
        print("  url:", res.url[:220])
        body = (res.text or "").strip()
        print("  body:", body[:400])
        try:
            print("  json:", json.dumps(res.json, ensure_ascii=False)[:400])
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
