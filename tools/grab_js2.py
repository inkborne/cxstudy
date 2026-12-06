# -*- coding: utf-8 -*-
"""用 CDP 的 Page.getResourceTree 一次性拿到页面加载过的所有脚本。

比监听 Network 事件可靠：事件会被 call() 消费掉，而 resourceTree 是查询式的，
连 iframe 里的资源都能一起拿到（播放器 JS 就挂在 cards iframe 里）。

    set CX_DATA_DIR=dist\\data
    python tools/grab_js2.py
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.browser.cdp_runner import CDP, CLICK_JS, EDGE_CANDIDATES  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

OUT = ROOT / "_js2"
KEYS = ("multimedia/log", "getEnc", "dytime", "attDurationEnc", "isdrag",
        "videoFaceCaptureEnc", "playbackRate", "currentTime")


def collect(tree: dict, out: list[dict]) -> None:
    for r in tree.get("resources") or []:
        out.append(r)
    for child in tree.get("childFrames") or []:
        collect(child.get("frameTree") or {}, out)


def main() -> int:
    acc = AccountRepo.list_all()[-1]
    session = AccountSession(acc)
    courses = [c for c in CourseRepo.list_for_account(acc["id"]) if "可编程" in c["name"]]
    course = courses[0]
    tasks = [t for t in TaskRepo.list_for_course(course["id"]) if t["task_type"] == "video"]
    task = tasks[0]
    enc = session.api.get_chapter_enc(course["course_id"], course["clazz_id"],
                                      task["knowledge_id"] or "")
    url = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
           f"chapterId={task['knowledge_id']}&courseId={course['course_id']}"
           f"&clazzid={course['clazz_id']}&cpi={course.get('cpi') or ''}"
           f"&enc={enc}&mooc2=1")
    print("章节:", task["title"][:40])

    prof = tempfile.mkdtemp(prefix="cxjs_")
    proc = subprocess.Popen([EDGE_CANDIDATES[0], "--remote-debugging-port=9688",
                             f"--user-data-dir={prof}", "--no-first-run",
                             "--no-default-browser-check", "--mute-audio",
                             "--disable-gpu", "--no-sandbox",
                             "--window-position=40,40", "--window-size=1280,860",
                             "about:blank"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=0x08000000)
    try:
        cdp = CDP(9688)
        cdp.attach(timeout=25)
        time.sleep(3)
        for name, value in session.cookies().items():
            try:
                cdp.call("Network.setCookie", name=str(name), value=str(value),
                         domain=".chaoxing.com", path="/")
            except Exception:
                pass
        cdp.call("Page.enable")
        cdp.call("Network.enable")
        cdp.call("Page.navigate", url=url)
        print("等待播放器加载…")
        time.sleep(15)
        # 点一下播放，触发播放器模块加载
        try:
            import json as _json

            data = _json.loads(cdp.evaluate(CLICK_JS) or "{}")
            tgt = data.get("btn") or data.get("video")
            if tgt:
                for kind in ("mousePressed", "mouseReleased"):
                    cdp.call("Input.dispatchMouseEvent", type=kind, x=int(tgt["x"]),
                             y=int(tgt["y"]), button="left", clickCount=1, buttons=1)
                print("已点击播放器")
        except Exception as exc:
            print("点击失败:", str(exc)[:80])
        time.sleep(12)

        res: list[dict] = []
        try:
            tree = cdp.call("Page.getResourceTree") or {}
            collect(tree.get("frameTree") or {}, res)
        except Exception as exc:
            print("getResourceTree 失败:", str(exc)[:120])
        print(f"\n页面加载的资源共 {len(res)} 个")

        js_urls = []
        for r in res:
            u = r.get("url") or ""
            if ".js" in u and u.startswith("http"):
                js_urls.append(u)
        js_urls = list(dict.fromkeys(js_urls))
        print(f"其中 JS {len(js_urls)} 个\n")

        OUT.mkdir(exist_ok=True)
        http = session.client
        for i, u in enumerate(js_urls):
            try:
                r = http.get(u, headers={"Referer": url})
                body = r.text or ""
            except Exception as exc:
                print(f"  ! {u[-60:]} {str(exc)[:40]}")
                continue
            if len(body) < 200:
                continue
            name = (u.split("/")[-1].split("?")[0] or f"js{i}.js")[:60]
            (OUT / name).write_text(body, encoding="utf-8", errors="ignore")
            found = [k for k in KEYS if k in body]
            mark = "★" if found else " "
            print(f"  {mark} {name:44} {len(body):>8}B  {', '.join(found)}")
        print(f"\n已存到 {OUT}")
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())

