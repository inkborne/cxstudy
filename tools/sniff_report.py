# -*- coding: utf-8 -*-
"""抓学习通真实的进度上报包（CDP Network 域）。

目的：拿到 ``multimedia/log`` 的完整 URL 与参数，反推 ``enc`` 签名算法，
从而可以「直接发包上报进度」而不用真的播视频。

    set CX_DATA_DIR=dist\\data
    python tools/sniff_report.py [课程名关键字]
"""

from __future__ import annotations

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

from app.browser.cdp_runner import CDP, EDGE_CANDIDATES  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

import subprocess
import tempfile


def main() -> int:
    keyword = sys.argv[1] if len(sys.argv) > 1 else "可编程"
    acc = AccountRepo.list_all()[0]
    session = AccountSession(acc)
    course = [c for c in CourseRepo.list_for_account(acc["id"]) if keyword in c["name"]][0]
    tasks = [t for t in TaskRepo.list_for_course(course["id"]) if t["task_type"] == "video"]
    tasks = [t for t in tasks if t["duration"] > 0]
    tasks.sort(key=lambda t: t["duration"])
    task = tasks[0]
    enc = session.api.get_chapter_enc(course["course_id"], course["clazz_id"],
                                      task["knowledge_id"] or "")
    url = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
           f"chapterId={task['knowledge_id']}&courseId={course['course_id']}"
           f"&clazzid={course['clazz_id']}&cpi={course.get('cpi') or ''}"
           f"&enc={enc}&mooc2=1")
    print("task:", task["title"], "duration:", task["duration"])

    edge = EDGE_CANDIDATES[0]
    prof = tempfile.mkdtemp(prefix="cxsniff_")
    proc = subprocess.Popen([edge, "--remote-debugging-port=9611",
                             f"--user-data-dir={prof}", "--no-first-run",
                             "--no-default-browser-check", "--mute-audio",
                             "--autoplay-policy=no-user-gesture-required",
                             "--window-position=40,40", "--window-size=1280,860",
                             "about:blank"])
    hits: list[dict] = []
    try:
        cdp = CDP(9611)
        cdp.attach(timeout=25)
        for name, value in session.cookies().items():
            try:
                cdp.call("Network.setCookie", name=str(name), value=str(value),
                         domain=".chaoxing.com", path="/")
            except Exception:
                pass
        cdp.call("Network.enable")
        cdp.call("Page.navigate", url=url)
        print("导航完成，等待页面加载…")

        def pump(seconds: float) -> None:
            """边等边读 WebSocket，收集网络事件（不读的话事件会堆在缓冲区）。"""
            end = time.time() + seconds
            while time.time() < end:
                try:
                    msg = json.loads(cdp.ws.recv(timeout=2))
                except Exception:
                    continue
                if msg.get("method") != "Network.requestWillBeSent":
                    continue
                req = (msg.get("params") or {}).get("request") or {}
                u = req.get("url", "")
                if "multimedia/log" in u or "knowledge/cards" in u:
                    hits.append({"url": u, "method": req.get("method"),
                                 "headers": req.get("headers", {}),
                                 "postData": req.get("postData")})
                    print(f"\n[{len(hits)}] {req.get('method')} {u[:400]}")
                    if hits[-1]["postData"]:
                        print("   post:", str(hits[-1]["postData"])[:200])

        pump(15)

        # 点播放（真实鼠标）
        from app.browser.cdp_runner import CLICK_JS
        try:
            data = json.loads(cdp.evaluate(CLICK_JS) or "{}")
            tgt = data.get("btn") or data.get("video")
            if tgt:
                for kind in ("mousePressed", "mouseReleased"):
                    cdp.call("Input.dispatchMouseEvent", type=kind, x=int(tgt["x"]),
                             y=int(tgt["y"]), button="left", clickCount=1, buttons=1)
                print("已点击播放器")
        except Exception as exc:
            print("click failed:", exc)

        pump(45)
    finally:
        try:
            proc.terminate()
        except Exception:
            pass

    out = Path(ROOT) / "_sniff.json"
    out.write_text(json.dumps(hits, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n共抓到 {len(hits)} 条 -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
