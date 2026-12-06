# -*- coding: utf-8 -*-
"""在真实播放器中高速播完指定视频，交给页面自身完成上报。

用于 HTTP multimedia/log 能写入 playTime、但服务端坚持 isPassed=false
的少数 M4V。播放器只使用临时 Cookie profile，结束后关闭。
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

from app.browser.cdp_runner import (  # noqa: E402
    ACTIVATE_TARGET_JS,
    CdpPlaybackRunner,
)
from app.browser.page_runner import chapter_url  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

START = r"""
(function(){
  const TARGET = %TARGET%;
  const entries = [];
  function collect(doc, hint, depth) {
    if (!doc || depth > 10) return;
    entries.push({doc: doc, hint: hint || ''});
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
  const docs = entries.filter(e => e.hint.indexOf(TARGET) >= 0).map(e => e.doc);
  function findVideo(doc) {
    try {
      for (const v of doc.querySelectorAll('video')) {
        const src = v.currentSrc || v.src || '';
        if (src.indexOf('http') === 0) return v;
      }
    } catch (e) {}
    return null;
  }
  let v = null;
  for (const d of docs) { v = findVideo(d); if (v) break; }
  if (!v) return JSON.stringify({ok: false, why: 'target video not loaded'});
  v.muted = true;
  try { v.playbackRate = %RATE%; } catch (e) {}
  try {
    if (%SEEK_TAIL%) v.currentTime = Math.max(0, (v.duration || 0) - 5);
  } catch (e) {}
  try { v.play(); } catch (e) {}
  return JSON.stringify({
    ok: true, t: v.currentTime, d: v.duration, paused: v.paused,
    ended: v.ended, rate: v.playbackRate, ready: v.readyState,
  });
})()
"""

STATE = r"""
(function(){
  const TARGET = %TARGET%;
  const entries = [];
  function collect(doc, hint, depth) {
    if (!doc || depth > 10) return;
    entries.push({doc: doc, hint: hint || ''});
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
  const docs = entries.filter(e => e.hint.indexOf(TARGET) >= 0).map(e => e.doc);
  let v = null;
  for (const d of docs) {
    try {
      for (const x of d.querySelectorAll('video')) {
        const src = x.currentSrc || x.src || '';
        if (src.indexOf('http') === 0) { v = x; break; }
      }
    } catch (e) {}
    if (v) break;
  }
  if (!v) return JSON.stringify({ok: false, why: 'target video not loaded'});
  return JSON.stringify({
    ok: true, t: v.currentTime, d: v.duration, paused: v.paused,
    ended: v.ended, rate: v.playbackRate, ready: v.readyState,
  });
})()
"""

RESUME = r"""
(function(){
  const TARGET = %TARGET%;
  const entries = [];
  function collect(doc, hint, depth) {
    if (!doc || depth > 10) return;
    entries.push({doc: doc, hint: hint || ''});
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
  const docs = entries.filter(e => e.hint.indexOf(TARGET) >= 0).map(e => e.doc);
  for (const d of docs) {
    try {
      for (const v of d.querySelectorAll('video')) {
        const src = v.currentSrc || v.src || '';
        if (src.indexOf('http') !== 0) continue;
        v.muted = true;
        v.play();
        return JSON.stringify({ok: true, t: v.currentTime, paused: v.paused});
      }
    } catch (e) {}
  }
  return JSON.stringify({ok: false});
})()
"""


def state(cdp, target: str) -> dict:
    raw = cdp.evaluate(STATE.replace("%TARGET%", json.dumps(target)))
    try:
        return json.loads(raw or "{}")
    except ValueError:
        return {}

def resume(cdp, target: str) -> dict:
    raw = cdp.evaluate(RESUME.replace("%TARGET%", json.dumps(target)))
    try:
        return json.loads(raw or "{}")
    except ValueError:
        return {}


def main() -> int:
    task_id = int(sys.argv[1]) if len(sys.argv) > 1 else 1568
    deadline_s = float(sys.argv[2]) if len(sys.argv) > 2 else 60
    rate = float(sys.argv[3]) if len(sys.argv) > 3 else 16
    seek_tail = (sys.argv[4] == "tail") if len(sys.argv) > 4 else False
    account = AccountRepo.get(3)
    session = AccountSession(account)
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
        # 新版课程把视频拆在顶部多张卡片中，先切到任务所属卡片，
        # 否则目标 iframe 尚未加载，只能看到当前默认卡片。
        runner._select_task_card(task)
        cdp.evaluate(ACTIVATE_TARGET_JS.replace("__TARGET__", json.dumps(target)))
        time.sleep(3)
        runner._click_video(target)
        time.sleep(4)
        start_js = START.replace("%TARGET%", json.dumps(target)).replace(
            "%RATE%", f"{rate:g}").replace(
            "%SEEK_TAIL%", "true" if seek_tail else "false")
        print("start", cdp.evaluate(start_js), flush=True)
        started = time.time()
        last_print = 0.0
        last = {}
        while time.time() - started < deadline_s:
            last = state(cdp, target)
            now = time.time()
            if now - last_print >= 10 or last.get("ended"):
                print(json.dumps(last, ensure_ascii=False), flush=True)
                last_print = now
            if last.get("ok") and last.get("paused") and not last.get("ended"):
                resumed = resume(cdp, target)
                print("resume", json.dumps(resumed, ensure_ascii=False), flush=True)
            if last.get("ended") or (
                    last.get("d", 0) and last.get("t", 0) >= last["d"] - 0.5):
                break
            time.sleep(2)
        time.sleep(8)
        progress = session.api.get_server_progress(
            course["course_id"], course["clazz_id"])
        print("server", progress.get("done"), progress.get("total"),
              (progress.get("pending_by_kid") or {}).get(task["knowledge_id"]))
    finally:
        runner.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
