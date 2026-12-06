# -*- coding: utf-8 -*-
"""在真实播放器上下文触发一次 ended 上报，验证单包完成。"""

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
    NET_HOOK_JS,
    READ_NET_JS,
    CdpPlaybackRunner,
)
from app.browser.page_runner import chapter_url  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

TRIGGER = r"""
(function(){
  const TARGET = %TARGET%;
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
    const w = e.win;
    const players = w && w.videojs && w.videojs.getPlayers
      ? (w.videojs.getPlayers() || {}) : {};
    for (const id in players) {
      const p = players[id];
      if (!p || typeof p.currentTime !== 'function') continue;
      const duration = Number(p.duration() || 0);
      try { p.currentTime(duration); } catch (err) { return JSON.stringify({ok:false, why:'seek '+err}); }
      try { p.trigger('ended'); } catch (err) { return JSON.stringify({ok:false, why:'ended '+err}); }
      return JSON.stringify({ok:true, id:id, duration:duration, current:p.currentTime()});
    }
  }
  return JSON.stringify({ok:false, why:'player not found'});
})()
"""


def main() -> int:
    task_id = int(sys.argv[1])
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
        cdp.evaluate(ACTIVATE_TARGET_JS.replace("__TARGET__", json.dumps(target)))
        time.sleep(3)
        runner._click_video(target)
        time.sleep(4)
        print("hook", cdp.evaluate(NET_HOOK_JS), flush=True)
        print("trigger", cdp.evaluate(
            TRIGGER.replace("%TARGET%", json.dumps(target))), flush=True)
        time.sleep(6)
        print("net", cdp.evaluate(READ_NET_JS), flush=True)
    finally:
        runner.close()
    time.sleep(5)
    cards = session.api.get_cards(
        course["course_id"], course["clazz_id"], task["knowledge_id"],
        num=0, cpi=course.get("cpi") or "")
    remote = next((x for x in cards.get("tasks", [])
                   if str(x.get("job_id")) == str(task["job_id"])), {})
    progress = session.api.get_server_progress(
        course["course_id"], course["clazz_id"])
    print("cards", {
        "filed": remote.get("filed"),
        "play_ms": remote.get("play_ms"),
        "has_job": remote.get("has_job"),
    }, flush=True)
    print("server", progress.get("done"), progress.get("total"), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
