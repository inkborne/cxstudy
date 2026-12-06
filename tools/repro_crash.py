# -*- coding: utf-8 -*-
"""复现「点开始刷课就闪退」。

    set CX_DATA_DIR=dist\\data
    python tools/repro_crash.py [course_ref]
"""

from __future__ import annotations

import faulthandler
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_OPENGL", "software")
os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--autoplay-policy=no-user-gesture-required --no-sandbox "
    "--disable-gpu --disable-gpu-compositing --disable-software-rasterizer "
    "--disable-background-timer-throttling --disable-renderer-backgrounding "
    "--disable-backgrounding-occluded-windows",
)

faulthandler.enable()

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.core.bus import EV_LOG, EV_TASK, bus  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402
from app.engines.account import account_manager  # noqa: E402


def main() -> int:
    course_ref = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    bus.on(EV_LOG, lambda p: print(f"[{p['level']}] {p['module']}: {p['message'][:140]}", flush=True))
    played = {"n": 0}

    def on_task(p: dict) -> None:
        if p.get("state") == "playing" and played["n"] < 6:
            played["n"] += 1
            print(f"[PLAYING] {p.get('title','')[:20]} {p.get('current_time')}/{p.get('duration')} "
                  f"media={p.get('media_count')}", flush=True)

    bus.on(EV_TASK, on_task)

    QApplication.setAttribute(__import__("PySide6.QtCore", fromlist=["Qt"]).Qt.AA_ShareOpenGLContexts, True)
    app = QApplication([])
    apply_theme(app)

    accounts = AccountRepo.list_all()
    if not accounts:
        print("no account")
        return 1
    acc = accounts[0]
    courses = CourseRepo.list_for_account(acc["id"])
    if not course_ref and courses:
        course_ref = int(courses[0]["id"])
    course = CourseRepo.get(course_ref)
    print(f"account={acc['uid']} course={course['name']} "
          f"tasks={TaskRepo.counts(course_ref)}", flush=True)

    win = MainWindow()
    win.show()
    win.current_account_id = acc["id"]
    account_manager.get(acc["id"])

    def start() -> None:
        print("=== 触发开始刷课 ===", flush=True)
        try:
            win._start_courses([course_ref])
            print("=== 提交完成，进入事件循环 ===", flush=True)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            app.quit()

    QTimer.singleShot(1500, start)
    QTimer.singleShot(120_000, app.quit)
    code = app.exec()
    print(f"=== 退出 code={code} ===", flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
