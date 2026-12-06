# -*- coding: utf-8 -*-
"""验证核心假设：真实 Edge 里学习通视频能不能播。

    set CX_DATA_DIR=dist\\data
    python tools/probe_playwright.py [课程名关键字]

只做只读探测，不改学习通数据。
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

from app.core.repo import AccountRepo, ChapterRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

PROBE = """
(() => {
  const media = Array.from(document.querySelectorAll('video, audio'));
  const out = { n: media.length, items: [] };
  for (const v of media) {
    out.items.push({
      src: (v.currentSrc || v.src || '').slice(0, 90),
      dur: v.duration || 0,
      cur: v.currentTime || 0,
      paused: v.paused,
      ready: v.readyState
    });
  }
  return JSON.stringify(out);
})()
"""

DEEP_PROBE = """
(() => {
  const docs = [document];
  for (let i = 0; i < docs.length && docs.length < 12; i++) {
    try { docs[i].querySelectorAll('iframe').forEach(f => {
      try { const d = f.contentDocument; if (d && docs.indexOf(d) < 0) docs.push(d); } catch (e) {}
    }); } catch (e) {}
  }
  const items = [];
  for (const d of docs) {
    let vs = [];
    try { vs = d.querySelectorAll('video, audio'); } catch (e) {}
    for (const v of vs) {
      items.push({src: (v.currentSrc || v.src || '').slice(0, 90), dur: v.duration || 0,
                  cur: v.currentTime || 0, paused: v.paused, ready: v.readyState});
    }
  }
  const btns = [];
  for (const d of docs) {
    for (const sel of ['.vjs-big-play-button', '.vjs-play-control', '[class*=play]']) {
      try { const el = d.querySelector(sel); if (el) {
        const r = el.getBoundingClientRect();
        if (r.width > 0) btns.push({sel, x: Math.round(r.left + r.width/2),
                                    y: Math.round(r.top + r.height/2), w: Math.round(r.width)});
      } } catch (e) {}
    }
  }
  return JSON.stringify({docs: docs.length, items, btns: btns.slice(0, 6)});
})()
"""


def main() -> int:
    keyword = sys.argv[1] if len(sys.argv) > 1 else "可编程"
    acc = AccountRepo.list_all()[0]
    session = AccountSession(acc)
    course = [c for c in CourseRepo.list_for_account(acc["id"]) if keyword in c["name"]][0]
    chapters = ChapterRepo.list_for_course(course["id"])
    tasks = [t for t in TaskRepo.list_for_course(course["id"]) if t["task_type"] == "video"]
    if not tasks:
        print("no video task")
        return 1
    task = tasks[0]
    enc = session.api.get_chapter_enc(course["course_id"], course["clazz_id"],
                                      task["knowledge_id"] or "")
    url = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
           f"chapterId={task['knowledge_id']}&courseId={course['course_id']}"
           f"&clazzid={course['clazz_id']}&cpi={course.get('cpi') or ''}"
           f"&enc={enc}&mooc2=1")
    print("course:", course["name"])
    print("task:", task["title"])
    print("url:", url[:140])

    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            channel="msedge", headless=False,
            args=["--autoplay-policy=no-user-gesture-required",
                  "--disable-blink-features=AutomationControlled",
                  "--mute-audio"],
        )
        ctx = browser.new_context(
            viewport={"width": 1280, "height": 860},
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 Edg/124.0.0.0"),
        )
        cookies = []
        for name, value in session.cookies().items():
            cookies.append({"name": name, "value": str(value),
                            "domain": ".chaoxing.com", "path": "/"})
        ctx.add_cookies(cookies)
        page = ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        print("loaded:", page.url[:120])

        for i in range(6):
            time.sleep(3)
            try:
                raw = page.evaluate(DEEP_PROBE)
            except Exception as exc:
                print(f"  probe#{i} failed: {exc}")
                continue
            data = json.loads(raw)
            items = data.get("items") or []
            print(f"\n--- probe#{i} docs={data.get('docs')} media={len(items)} btns={len(data.get('btns') or [])}")
            for it in items:
                print("   video:", json.dumps(it, ensure_ascii=False))
            for b in (data.get("btns") or [])[:3]:
                print("   btn:", json.dumps(b, ensure_ascii=False))

        # 试着点一下播放按钮，再看进度
        try:
            data = json.loads(page.evaluate(DEEP_PROBE))
            btn = (data.get("btns") or [None])[0]
            if btn:
                print(f"\n点击播放按钮 {btn['sel']} @({btn['x']},{btn['y']})")
                page.mouse.click(btn["x"], btn["y"])
                time.sleep(6)
                after = json.loads(page.evaluate(DEEP_PROBE))
                print("点击后:", json.dumps(after.get("items"), ensure_ascii=False)[:400])
            else:
                print("\n没有可点的播放按钮")
        except Exception as exc:
            print("click failed:", exc)

        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
