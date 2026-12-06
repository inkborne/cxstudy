# -*- coding: utf-8 -*-
"""按 Global Speed 的属性锁方式测试课时倍速是否能保持。"""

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

START = r"""
(function(){
  const TARGET = %TARGET%;
  const SPEED = %SPEED%;
  const docs = [];
  function collect(doc, hint, depth) {
    if (!doc || depth > 10) return;
    docs.push({doc: doc, win: doc.defaultView, hint: hint || ''});
    try {
      doc.querySelectorAll('iframe').forEach(f => {
        let d = null;
        try { d = f.contentDocument; } catch (e) {}
        if (!d) return;
        const data = f.getAttribute('data') || f.getAttribute('module') || '';
        collect(d, data || hint, depth + 1);
      });
    } catch (e) {}
  }
  collect(document, '', 0);
  for (const e of docs.filter(x => x.hint.indexOf(TARGET) >= 0)) {
    const v = Array.from(e.doc.querySelectorAll('video')).find(
      x => (x.currentSrc || x.src || '').indexOf('http') === 0
    );
    if (!v) continue;
    const proto = e.win.HTMLMediaElement.prototype;
    const rate = Object.getOwnPropertyDescriptor(proto, 'playbackRate');
    const defRate = Object.getOwnPropertyDescriptor(proto, 'defaultPlaybackRate');
    if (v.__cxRateLock) {
      rate.set.call(v, SPEED);
      return JSON.stringify({ok:true, already:true, rate:rate.get.call(v)});
    }
    v.__cxRateLock = true;
    const block = () => {};
    try {
      Object.defineProperty(v, 'playbackRate', {
        configurable: true, enumerable: rate.enumerable,
        get: rate.get, set: block,
      });
    } catch (err) {}
    try {
      Object.defineProperty(v, 'defaultPlaybackRate', {
        configurable: true, enumerable: defRate.enumerable,
        get: defRate.get, set: block,
      });
    } catch (err) {}
    rate.set.call(v, SPEED);
    defRate.set.call(v, SPEED);
    v.preservesPitch = true;
    v.webkitPreservesPitch = true;
    try { v.play(); } catch (err) {}
    const enforce = () => {
      if (!v.__cxRateLock) return;
      if (rate.get.call(v) !== SPEED) rate.set.call(v, SPEED);
      if (defRate.get.call(v) !== SPEED) defRate.set.call(v, SPEED);
      if (v.paused && !v.ended) {
        try { v.play(); } catch (err) {}
      }
    };
    v.addEventListener('ratechange', enforce, true);
    const timer = setInterval(enforce, 500);
    v.__cxRateTimer = timer;
    return JSON.stringify({ok:true, rate:rate.get.call(v), duration:v.duration});
  }
  return JSON.stringify({ok:false, why:'target video not found'});
})()
"""


def state(cdp, target: str) -> dict:
    try:
        return json.loads(cdp.evaluate(
            PROBE_JS.replace("__TARGET__", json.dumps(target)))) or {}
    except Exception as exc:
        return {"error": str(exc)}


def main() -> int:
    task_id = int(sys.argv[1])
    speed = float(sys.argv[2]) if len(sys.argv) > 2 else 2.0
    seconds = float(sys.argv[3]) if len(sys.argv) > 3 else 30
    session = AccountSession(AccountRepo.get(3))
    task = TaskRepo.get(task_id)
    course = CourseRepo.get(int(task["course_ref"]))
    target = str(task["object_id"])
    enc = session.api.get_chapter_enc(
        course["course_id"], course["clazz_id"], task["knowledge_id"])
    url = chapter_url(course, task, enc)
    runner = CdpPlaybackRunner(session)
    try:
        runner.ensure(url)
        cdp = runner._cdp
        cdp.call("Page.navigate", url=url)
        time.sleep(15)
        cdp.evaluate(ACTIVATE_TARGET_JS.replace("__TARGET__", json.dumps(target)))
        time.sleep(3)
        runner._click_video(target)
        time.sleep(3)
        print("start", cdp.evaluate(
            START.replace("%TARGET%", json.dumps(target)).replace(
                "%SPEED%", f"{speed:g}")), flush=True)
        started = time.time()
        while time.time() - started < seconds:
            time.sleep(5)
            print(f"t+{time.time()-started:.0f}s", state(cdp, target), flush=True)
    finally:
        runner.close()
    time.sleep(5)
    cards = session.api.get_cards(
        course["course_id"], course["clazz_id"], task["knowledge_id"],
        num=0, cpi=course.get("cpi") or "")
    remote = next((x for x in cards.get("tasks", [])
                   if str(x.get("job_id")) == str(task["job_id"])), {})
    print("cards", remote.get("filed"), remote.get("play_ms"),
          remote.get("has_job"), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
