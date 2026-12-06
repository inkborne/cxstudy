# -*- coding: utf-8 -*-
"""验证播放器进度条是否接受一次真实鼠标点击跳转。"""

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

from app.browser.cdp_runner import (  # noqa: E402
    ACTIVATE_TARGET_JS,
    PROBE_JS,
    CdpPlaybackRunner,
)
from app.browser.page_runner import chapter_url  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

RECT = r"""
(function(){
  function find(doc, depth, ox, oy) {
    if (depth > 10) return null;
    try {
      const el = doc.querySelector('.vjs-progress-holder');
      if (el) {
        const r = el.getBoundingClientRect();
        if (r.width > 50) {
          try {
            doc.querySelectorAll('[class*="writeNote"]').forEach(x => {
              x.style.pointerEvents = 'none';
            });
          } catch (e) {}
          let hit = null;
          try {
            const h = doc.elementFromPoint(r.left+r.width*0.9, r.top+r.height/2);
            if (h) hit = {tag:h.tagName, cls:String(h.className||'').slice(0,100), id:String(h.id||'')};
          } catch (e) {}
          const extra = [];
          try {
            doc.querySelectorAll('.vjs-progress-control,.vjs-progress-holder,.writeNote_vid_text').forEach(v => {
              const vr=v.getBoundingClientRect();
              extra.push({cls:String(v.className||'').slice(0,80),
                          x:Math.round(vr.left),y:Math.round(vr.top),
                          w:Math.round(vr.width),h:Math.round(vr.height)});
            });
          } catch(e) {}
          return {x:r.left+ox,y:r.top+oy,w:r.width,h:r.height,hit:hit,extra:extra};
        }
      }
    } catch (e) {}
    try {
      for (const f of doc.querySelectorAll('iframe')) {
        let d = null; try { d = f.contentDocument; } catch (e) {}
        if (!d) continue;
        const fr = f.getBoundingClientRect();
        const got = find(d, depth + 1, ox+fr.left, oy+fr.top);
        if (got) return got;
      }
    } catch (e) {}
    return null;
  }
  return JSON.stringify(find(document, 0, 0, 0));
})()
"""


def probe(cdp, target: str) -> dict:
    try:
        return json.loads(cdp.evaluate(PROBE_JS.replace(
            "__TARGET__", json.dumps(target)))) or {}
    except Exception:
        return {}


def main() -> int:
    task_id = int(sys.argv[1])
    ratio = float(sys.argv[2]) if len(sys.argv) > 2 else 0.9
    session = AccountSession(AccountRepo.get(3))
    task = TaskRepo.get(task_id)
    course = CourseRepo.get(int(task["course_ref"]))
    target = str(task["object_id"])
    enc = session.api.get_chapter_enc(
        course["course_id"], course["clazz_id"], task["knowledge_id"])
    runner = CdpPlaybackRunner(session)
    try:
        url = chapter_url(course, task, enc)
        runner.ensure(url)
        cdp = runner._cdp
        cdp.call("Page.navigate", url=url)
        time.sleep(15)
        runner._select_task_card(task)
        cdp.evaluate(ACTIVATE_TARGET_JS.replace(
            "__TARGET__", json.dumps(target)))
        time.sleep(3)
        runner._click_video(target)
        time.sleep(6)
        before = probe(cdp, target)
        rect = json.loads(cdp.evaluate(RECT) or "null")
        print("before", before, flush=True)
        print("rect", rect, flush=True)
        if not rect:
            return 1
        x = float(rect["x"]) + float(rect["w"]) * ratio
        y = float(rect["y"]) + max(1.0, float(rect["h"]) / 2)
        cdp.call("Input.dispatchMouseEvent", type="mouseMoved",
                 x=x, y=y, button="none", buttons=0)
        cdp.call("Input.dispatchMouseEvent", type="mousePressed",
                 x=x, y=y, button="left", buttons=1, clickCount=1)
        time.sleep(0.15)
        cdp.call("Input.dispatchMouseEvent", type="mouseReleased",
                 x=x, y=y, button="left", buttons=0, clickCount=1)
        time.sleep(2)
        print("after", probe(cdp, target), flush=True)
        runner._click_video(target)
        time.sleep(3)
        print("resumed", probe(cdp, target), flush=True)
    finally:
        runner.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
