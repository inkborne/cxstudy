# -*- coding: utf-8 -*-
"""实测页面模式能否真的完成一个视频任务点。

    python tools/test_page_job.py [video|document|quiz] [task_index]

会在屏幕外打开真实页面、自动播放，并等任务点被标记完成（最长 15 分钟）。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--autoplay-policy=no-user-gesture-required "
    "--disable-background-timer-throttling --disable-renderer-backgrounding "
    "--disable-backgrounding-occluded-windows",
)

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtNetwork import QNetworkCookie  # noqa: E402
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.browser.page_runner import _PageJob  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


def main() -> int:
    kind = sys.argv[1] if len(sys.argv) > 1 else "video"
    tindex = int(sys.argv[2]) if len(sys.argv) > 2 else 0

    acc = AccountRepo.list_all()[0]
    course = CourseRepo.list_for_account(acc["id"])[0]
    session = AccountSession(acc)
    tasks = [t for t in TaskRepo.list_for_course(course["id"]) if t["task_type"] == kind]
    if not tasks:
        print(f"no {kind} task")
        return 1
    task = tasks[tindex]
    print(f"task: [{task['task_type']}] {task['title']} kid={task['knowledge_id']} "
          f"dur={task['duration']}")

    enc = session.api.get_chapter_enc(course["course_id"], course["clazz_id"],
                                      task["knowledge_id"] or "")
    print("enc:", enc)

    app = QApplication([])
    profile = QWebEngineProfile("pagejob", app)
    store = profile.cookieStore()
    for name, value in session.cookies().items():
        c = QNetworkCookie(str(name).encode(), str(value).encode())
        c.setDomain(".chaoxing.com")
        c.setPath("/")
        store.setCookie(c)

    request = {"uid": session.uid, "course": course, "task": task, "enc": enc,
               "account_id": session.account_id, "box": {}, "event": None}
    job = _PageJob(request, profile_manager_like(app, profile))
    job.finished.connect(lambda ok: (print("\n=== RESULT:", ok), app.quit()))
    QTimer.singleShot(300, job.start)
    QTimer.singleShot(15 * 60 * 1000, app.quit)
    print("running page job…（最长 15 分钟）")
    return app.exec()


def profile_manager_like(app, profile):
    """给 _PageJob 用的最小 ProfileManager 替身。"""
    class _PM:
        def profile_for(self, uid):
            return profile
    return _PM()


if __name__ == "__main__":
    sys.exit(main())
