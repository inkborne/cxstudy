# -*- coding: utf-8 -*-
"""对单个视频执行 HTTP 单包或多包上报，可覆盖播放器生成的 face enc。"""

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
from app.engines.media_report import MediaReporter  # noqa: E402

MODULE = "probe"


def main() -> int:
    task_id = int(sys.argv[1])
    mode = sys.argv[2] if len(sys.argv) > 2 else "single"
    face = sys.argv[3] if len(sys.argv) > 3 else ""
    bus.on(EV_LOG, lambda p: print(
        f"[{p['level']}] {p['module']}: {p['message']}", flush=True))
    account = AccountRepo.get(3)
    session = AccountSession(account)
    task = dict(TaskRepo.get(task_id))
    course = CourseRepo.get(int(task["course_ref"]))
    extra = dict(task.get("extra") or {})
    if face:
        extra["videoFaceCaptureEnc"] = face
    task["extra"] = extra
    reporter = MediaReporter(session)
    reporter.config["speed.single_packet"] = "1" if mode == "single" else "0"
    try:
        print("report", mode, "face", bool(face),
              "result", reporter.report_task(course, task), flush=True)
    except Exception as exc:
        print("report_error", type(exc).__name__, str(exc), flush=True)
    time.sleep(10)
    cards = session.api.get_cards(
        course["course_id"], course["clazz_id"], task["knowledge_id"], num=0,
        cpi=course.get("cpi") or "")
    print("cards", [(x.get("title"), x.get("filed"), x.get("play_ms"),
                     x.get("has_job")) for x in cards.get("tasks", [])], flush=True)
    progress = session.api.get_server_progress(
        course["course_id"], course["clazz_id"])
    print("server", progress.get("done"), progress.get("total"),
          (progress.get("pending_by_kid") or {}).get(task["knowledge_id"]),
          flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
