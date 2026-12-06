# -*- coding: utf-8 -*-
"""真·秒刷测试：不发视频，直接按签名规则推进度上报。

    set CX_DATA_DIR=dist\\data
    python tools/test_speed.py [chapter_ref]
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

from app.core.bus import EV_LOG, bus  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402
from app.engines.media_report import MediaReporter, media_enc  # noqa: E402


def main() -> int:
    want_ch = int(sys.argv[1]) if len(sys.argv) > 1 else 576
    bus.on(EV_LOG, lambda p: print(f"   [{p['level']}] {p['module']}: {p['message'][:150]}",
                                   flush=True))
    acc = AccountRepo.list_all()[-1]
    session = AccountSession(acc)
    courses = [c for c in CourseRepo.list_for_account(acc["id"]) if "可编程" in c["name"]]
    course = courses[0]
    all_tasks = TaskRepo.list_for_course(course["id"])
    tasks = [t for t in all_tasks
             if t.get("chapter_ref") == want_ch and t["task_type"] == "video"]
    if not tasks:
        tasks = [t for t in all_tasks if t["task_type"] == "video"][:1]
    task = tasks[0]
    print(f"课程={course['name']} clazz={course['clazz_id']}")
    print(f"任务={task['title'][:40]} chapter_ref={task.get('chapter_ref')}")

    before = session.api.get_server_progress(course["course_id"], course["clazz_id"])
    print(f"服务端（前）: {before.get('done')}/{before.get('total')}")

    # 先打印视频元信息，确认字段齐
    meta = session.api.get_video_meta(
        str(task.get("object_id") or task.get("objectid") or ""),
        str(course["course_id"]), str(course["clazz_id"]))
    print("meta keys:", sorted(meta.keys()) if isinstance(meta, dict) else meta)
    if isinstance(meta, dict):
        for k in ("duration", "dtoken", "objectid", "jobid", "cpi",
                  "videoFaceCaptureEnc", "attDurationEnc", "otherInfo"):
            print(f"   {k} = {str(meta.get(k))[:100]}")

    reporter = MediaReporter(session)
    t0 = time.time()
    ok = reporter.report_task(course, task)
    print(f"\n=== report ok={ok} 用时={time.time()-t0:.1f}s")

    time.sleep(4)
    after = session.api.get_server_progress(course["course_id"], course["clazz_id"])
    print(f"服务端（后）: {after.get('done')}/{after.get('total')}")
    b, a = before.get("done"), after.get("done")
    if isinstance(a, int) and isinstance(b, int) and a > b:
        print(f">>> 记账成功：{b} -> {a}")
    else:
        print(">>> 服务端未变化")
    return 0


if __name__ == "__main__":
    sys.exit(main())

