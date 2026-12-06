# -*- coding: utf-8 -*-
"""读取目标视频播放器的运行时插件与进度条状态。"""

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

INSPECT = r"""
(function(){
  const TARGET = %TARGET%;
  const entries = [];
  function collect(doc, hint, depth) {
    if (!doc || depth > 10) return;
    entries.push({doc: doc, win: doc.defaultView, hint: hint || ''});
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
  const selected = entries.filter(e => e.hint.indexOf(TARGET) >= 0);
  const out = [];
  const frameAttrs = [];
  for (const e of entries) {
    try {
      e.doc.querySelectorAll('iframe').forEach(f => {
        const attrs = {};
        for (const a of f.attributes) attrs[a.name] = a.value;
        if (JSON.stringify(attrs).indexOf(TARGET) >= 0) frameAttrs.push(attrs);
      });
    } catch (err) {}
  }
  for (const e of selected) {
    const w = e.win;
    const players = w && w.videojs && w.videojs.getPlayers
      ? (w.videojs.getPlayers() || {}) : {};
    for (const id in players) {
      const p = players[id];
      const info = {
        id: id,
        paused: typeof p.paused === 'function' ? p.paused() : null,
        currentTime: typeof p.currentTime === 'function' ? p.currentTime() : null,
        duration: typeof p.duration === 'function' ? p.duration() : null,
        playbackRate: typeof p.playbackRate === 'function' ? p.playbackRate() : null,
        state: {
          canDragSeekBar: p.canDragSeekBar,
          disableSeek: p.disableSeek,
          dragCutOffTime: p.dragCutOffTime,
          firstSeek: p.firstSeek,
          ignoreSeek: p.ignoreSeek,
          seekLog: p.seekLog,
        },
        keys: Object.keys(p).filter(k => /seek|fast|retract|offset|speed|option|time/i.test(k)),
        options: p.options_ || null,
        children: [],
        progress: [],
      };
      try {
        const seek = p.seekBarControl;
        info.seekPlugin = seek ? {
          type: typeof seek,
          keys: Object.keys(seek),
          sendLog: typeof seek.sendLog,
          currentTime: typeof seek.currentTime,
          destroy: typeof seek.destroy,
          playerMatches: seek.player_ === p || seek.player === p,
        } : null;
      } catch (err) { info.seekPlugin = {error: String(err)}; }
      try {
        const bar = p.controlBar || p.getChild?.('ControlBar');
        if (bar) {
          info.children = (bar.children() || []).map(c => ({
            name: c.name_, id: c.id_, classes: c.el_ && c.el_.className,
            disabled: c.isDisabled ? c.isDisabled() : null,
          }));
        }
      } catch (err) { info.childrenError = String(err); }
      try {
        e.doc.querySelectorAll(
          '.vjs-progress-holder,.vjs-progress-control,.vjs-seek-bar,.vjs-play-progress'
        ).forEach(el => {
          const r = el.getBoundingClientRect();
          info.progress.push({
            cls: el.className, x: r.left, y: r.top, w: r.width, h: r.height,
            aria: el.getAttribute('aria-valuenow'),
            style: el.getAttribute('style'),
          });
        });
      } catch (err) { info.progressError = String(err); }
      out.push(info);
    }
  }
  const resources = [];
  for (const e of selected) {
    try {
      e.win.performance.getEntriesByType('resource').forEach(x => {
        if (/initdata|video|richvideo|status|knowledge/i.test(x.name)) {
          resources.push({name: x.name, type: x.initiatorType});
        }
      });
    } catch (err) {}
  }
  return JSON.stringify({players: out, frameAttrs: frameAttrs, resources: resources});
})()
"""


def main() -> int:
    task_id = int(sys.argv[1])
    session = AccountSession(AccountRepo.get(3))
    task = TaskRepo.get(task_id)
    course = CourseRepo.get(int(task["course_ref"]))
    enc = session.api.get_chapter_enc(
        course["course_id"], course["clazz_id"], task["knowledge_id"])
    url = chapter_url(course, task, enc)
    runner = CdpPlaybackRunner(session)
    try:
        runner.ensure(url)
        cdp = runner._cdp
        cdp.call("Page.navigate", url=url)
        time.sleep(15)
        runner._select_task_card(task)
        cdp.evaluate(ACTIVATE_TARGET_JS.replace(
            "__TARGET__", json.dumps(str(task["object_id"]))))
        time.sleep(3)
        runner._click_video(str(task["object_id"]))
        time.sleep(6)
        raw = cdp.evaluate(INSPECT.replace(
            "%TARGET%", json.dumps(str(task["object_id"]))))
        try:
            print(json.dumps(json.loads(raw or "{}"), ensure_ascii=False, indent=2))
        except ValueError:
            print(raw)
    finally:
        runner.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
