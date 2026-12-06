# -*- coding: utf-8 -*-
"""用正式 CDP 拖动链路验证视频拖尾完成。"""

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

from app.browser.cdp_runner import CdpPlaybackRunner  # noqa: E402
from app.core.bus import EV_LOG, bus  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


def main() -> int:
    task_id = int(sys.argv[1])
    bus.on(EV_LOG, lambda p: print(
        f"[{p['level']}] {p['module']}: {p['message']}", flush=True))
    session = AccountSession(AccountRepo.get(3))
    task = TaskRepo.get(task_id)
    course = CourseRepo.get(int(task["course_ref"]))
    enc = session.api.get_chapter_enc(
        course["course_id"], course["clazz_id"], task["knowledge_id"])
    runner = CdpPlaybackRunner(session)
    runner._seek_tail = True
    try:
        ok = runner.run_task(course, task, enc)
        print("run_task", ok, flush=True)
    finally:
        runner.close()
    time.sleep(8)
    cards = session.api.get_cards(
        course["course_id"], course["clazz_id"], task["knowledge_id"],
        num=0, cpi=course.get("cpi") or "")
    remote = next((x for x in (cards.get("tasks") or [])
                   if str(x.get("job_id")) == str(task["job_id"])), {})
    progress = session.api.get_server_progress(
        course["course_id"], course["clazz_id"])
    print("cards", {
        "filed": remote.get("filed"),
        "play_ms": remote.get("play_ms"),
        "has_job": remote.get("has_job"),
    }, flush=True)
    print("server", progress.get("done"), progress.get("total"),
          (progress.get("pending_by_kid") or {}).get(task["knowledge_id"]),
          flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
