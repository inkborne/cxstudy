# -*- coding: utf-8 -*-
"""端到端验证：用 CDP 真实播放一个视频任务，看是否达到 90% 并被服务端记账。

    set CX_DATA_DIR=dist\\data
    python tools/test_cdp_task.py [课程名关键字]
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

from app.browser.cdp_runner import cdp_executor_factory, close_all  # noqa: E402
from app.core.bus import EV_LOG, EV_TASK, bus  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


def main() -> int:
    keyword = sys.argv[1] if len(sys.argv) > 1 else "可编程"
    bus.on(EV_LOG, lambda p: print(f"   [{p['level']}] {p['module']}: {p['message'][:150]}",
                                   flush=True))
    seen = {"n": 0}

    def on_task(p: dict) -> None:
        if p.get("state") != "playing":
            return
        seen["n"] += 1
        if seen["n"] % 6 == 1:
            print(f"   [PLAY] {p.get('title','')[:22]} "
                  f"{p.get('current_time'):.0f}/{p.get('duration'):.0f}s", flush=True)

    bus.on(EV_TASK, on_task)

    acc = AccountRepo.list_all()[0]
    session = AccountSession(acc)
    course = [c for c in CourseRepo.list_for_account(acc["id"]) if keyword in c["name"]][0]
    videos = [t for t in TaskRepo.list_for_course(course["id"]) if t["task_type"] == "video"]
    videos = [t for t in videos if t["duration"] > 0]
    if not videos:
        print("no video task with duration")
        return 1
    videos.sort(key=lambda t: t["duration"])
    task = videos[0]
    print(f"course={course['name']}")
    print(f"task={task['title'][:40]} duration={task['duration']:.0f}s")

    before = session.api.get_server_progress(course["course_id"], course["clazz_id"])
    print(f"服务端进度（播放前）: {before.get('done')}/{before.get('total')}")

    executor = cdp_executor_factory(session)
    t0 = time.time()
    ok = executor(course, task)
    print(f"\n=== 结果 ok={ok} 用时={time.time()-t0:.0f}s")

    time.sleep(3)
    after = session.api.get_server_progress(course["course_id"], course["clazz_id"])
    print(f"服务端进度（播放后）: {after.get('done')}/{after.get('total')}")
    if (after.get("done") or 0) > (before.get("done") or 0):
        print(">>> 学习通已记账，这条路通了")
    else:
        print(">>> 服务端未变化（可能需要更长观看时间，或播放器上报有延迟）")

    close_all()
    return 0


if __name__ == "__main__":
    sys.exit(main())
