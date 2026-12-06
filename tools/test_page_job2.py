# -*- coding: utf-8 -*-
"""针对指定课程跑一次页面任务，失败时打印页面内容（定位「页面加载失败」）。

    python tools/test_page_job2.py <课程名关键字> [task_type] [index]
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--autoplay-policy=no-user-gesture-required --no-sandbox "
    "--disable-background-timer-throttling --disable-renderer-backgrounding "
    "--disable-backgrounding-occluded-windows",
)

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWebEngineCore import QWebEngineProfile  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.browser.page_runner import _PageJob  # noqa: E402
from app.core.bus import EV_LOG, bus  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


class _PM:
    def __init__(self, profile):
        self._p = profile

    def profile_for(self, uid):
        return self._p


def main() -> int:
    keyword = sys.argv[1] if len(sys.argv) > 1 else ""
    ttype = sys.argv[2] if len(sys.argv) > 2 else "document"
    tindex = int(sys.argv[3]) if len(sys.argv) > 3 else 0
    print("data dir:", paths.DATA_DIR)

    acc = AccountRepo.list_all()[0]
    session = AccountSession(acc)
    print("cookies in db:", len(session.cookies()))
    courses = CourseRepo.list_for_account(acc["id"])
    matched = [c for c in courses if keyword and keyword in c["name"]]
    if not matched:
        print("no course matched", keyword, "| sample:", [c["name"] for c in courses[:5]])
        return 1
    course = matched[0]
    tasks = [t for t in TaskRepo.list_for_course(course["id"]) if t["task_type"] == ttype]
    print(f"course={course['name']} type={ttype} tasks={len(tasks)}")
    if not tasks:
        print("no such task")
        return 1
    task = tasks[tindex]
    print(f"task={task['title']} kid={task['knowledge_id']}")

    enc = session.api.get_chapter_enc(course["course_id"], course["clazz_id"],
                                      task["knowledge_id"] or "")
    print("enc:", enc)

    app = QApplication([])
    profile = QWebEngineProfile("powertest", app)
    bus.on(EV_LOG, lambda p: print(f"   [{p['level']}] {p['module']}: {p['message'][:150]}"))
    from app.core.bus import EV_TASK

    see = {"n": 0}

    def _on_task(payload: dict) -> None:
        if payload.get("state") != "playing":
            return
        see["n"] += 1
        if see["n"] <= 5:
            print(f"   [PLAYING] {payload.get('chapter','')} · {payload.get('title','')[:24]} "
                  f"{payload.get('current_time')}/{payload.get('duration')}s "
                  f"media={payload.get('media_count')}")

    bus.on(EV_TASK, _on_task)

    request = {"uid": session.uid, "course": course, "task": task, "enc": enc,
               "account_id": session.account_id, "box": {}, "event": None}
    job = _PageJob(request, _PM(profile))

    def on_finished(ok: bool) -> None:
        print("\n=== RESULT:", ok)
        try:
            job.page.runJavaScript(
                "JSON.stringify({url: location.href, len: (document.body?document.body.innerText.length:0),"
                " text: (document.body?document.body.innerText:'').slice(0,400)})",
                0, lambda r: (print("   page:", r), app.quit()),
            )
            QTimer.singleShot(3000, app.quit)
        except Exception as exc:
            print("   dump failed:", exc)
            app.quit()

    job.finished.connect(on_finished)
    QTimer.singleShot(300, job.start)
    QTimer.singleShot(100 * 1000, app.quit)
    print("running page job…")
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
