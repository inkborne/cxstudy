# -*- coding: utf-8 -*-
"""验证「文档任务走内置浏览器」这条混合链路。

    set CX_DATA_DIR=dist\\data
    python tools/test_mixed_task.py [chapter_ref]
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import os

os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--autoplay-policy=no-user-gesture-required --no-sandbox --disable-gpu "
    "--disable-background-timer-throttling --disable-renderer-backgrounding",
)

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.browser.mixed import mixed_executor_factory  # noqa: E402
from app.core.bus import EV_LOG, EV_TASK, bus  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


def main() -> int:
    want_ch = int(sys.argv[1]) if len(sys.argv) > 1 else 573
    bus.on(EV_LOG, lambda p: print(f"   [{p['level']}] {p['module']}: {p['message'][:150]}",
                                   flush=True))

    accounts = AccountRepo.list_all()
    acc = accounts[-1]
    session = AccountSession(acc)
    courses = [c for c in CourseRepo.list_for_account(acc["id"])
               if "可编程" in c["name"]]
    course = courses[0]
    tasks = [t for t in TaskRepo.list_for_course(course["id"])
             if t.get("chapter_ref") == want_ch and t["task_type"] == "document"]
    if not tasks:
        print(f"chapter {want_ch} 没有 document 任务")
        all_doc = [t for t in TaskRepo.list_for_course(course["id"])
                   if t["task_type"] == "document"]
        tasks = all_doc[:1]
    task = tasks[0]
    print(f"账号={acc['uid']} 课程={course['name']} 任务={task['title'][:36]}")
    before = session.api.get_server_progress(course["course_id"], course["clazz_id"])
    print(f"服务端进度（前）: {before.get('done')}/{before.get('total')}")

    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    app = QApplication([])
    executor = mixed_executor_factory(session)
    t0 = time.time()
    ok = executor(course, task)
    print(f"\n=== 结果 ok={ok} 用时={time.time()-t0:.0f}s")
    time.sleep(3)
    after = session.api.get_server_progress(course["course_id"], course["clazz_id"])
    print(f"服务端进度（后）: {after.get('done')}/{after.get('total')}")
    app.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
