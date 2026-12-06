# -*- coding: utf-8 -*-
"""真实打开学习通视频，验证无窗口 Edge 能加载 H.264 并推进播放时间。"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.browser.cdp_runner import (  # noqa: E402
    PROBE_JS,
    CdpPlaybackRunner,
    browser_path,
)
from app.browser.page_runner import chapter_url  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

EnumProc = ctypes.WINFUNCTYPE(
    ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)


def visible_windows(pid: int) -> list[str]:
    out: list[str] = []

    def callback(hwnd, _lparam):
        owner = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(
            hwnd, ctypes.byref(owner))
        if owner.value != pid or not ctypes.windll.user32.IsWindowVisible(hwnd):
            return True
        length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
        title = ctypes.create_unicode_buffer(length + 1)
        ctypes.windll.user32.GetWindowTextW(hwnd, title, length + 1)
        out.append(title.value)
        return True

    ctypes.windll.user32.EnumWindows(EnumProc(callback), 0)
    return out


def main() -> int:
    task_id = int(sys.argv[1]) if len(sys.argv) > 1 else 1917
    session = AccountSession(AccountRepo.get(3))
    task = TaskRepo.get(task_id)
    course = CourseRepo.get(int(task["course_ref"]))
    enc = session.api.get_chapter_enc(
        course["course_id"], course["clazz_id"], task["knowledge_id"])
    url = chapter_url(course, task, enc)
    runner = CdpPlaybackRunner(session)
    try:
        runner.ensure(url)
        pid = runner._edge.pid if runner._edge else 0
        print("browser:", browser_path())
        print("visible_windows_before:", visible_windows(pid))
        runner._play(course, task, url, max_wait=18)
        state = json.loads(runner._cdp.evaluate(
            PROBE_JS.replace("__TARGET__", json.dumps(task["object_id"]))))
        print("media:", state.get("media"))
        print("visible_windows_after:", visible_windows(pid))
        media = state.get("media") or {}
        return 0 if float(media.get("dur") or 0) > 0 and float(
            media.get("cur") or 0) > 0 else 2
    finally:
        runner.close()


if __name__ == "__main__":
    raise SystemExit(main())
