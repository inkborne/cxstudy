# -*- coding: utf-8 -*-
"""抓取指定视频由播放器生成的 multimedia/log 请求。"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths
from app.core import db

paths.ensure_dirs()
db.init_db()

from app.browser.cdp_runner import (  # noqa: E402
    ACTIVATE_TARGET_JS,
    CdpPlaybackRunner,
    PROBE_JS,
)
from app.browser.page_runner import chapter_url  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

HOOK = r"""
(function(){
  const top = window.top || window;
  if (!top.__cxHits) top.__cxHits = [];
  if (window.__cxHooked) return 'already';
  window.__cxHooked = true;
  function rec(kind, url, body) {
    try { top.__cxHits.push({kind: kind, u: String(url),
                             body: body ? String(body).slice(0, 1000) : ''}); } catch (e) {}
  }
  try {
    const open = XMLHttpRequest.prototype.open;
    const send = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function(m, u) {
      this.__u = u;
      return open.apply(this, arguments);
    };
    XMLHttpRequest.prototype.send = function(body) {
      rec('xhr', this.__u, body);
      this.addEventListener('load', function() {
        try { rec('resp', this.__u, this.responseText); } catch (e) {}
      });
      return send.apply(this, arguments);
    };
  } catch (e) {}
  try {
    const fetch0 = window.fetch;
    if (fetch0) window.fetch = function(u, opts) {
      rec('fetch', u && u.url ? u.url : u, opts && opts.body);
      return fetch0.apply(this, arguments);
    };
  } catch (e) {}
  return 'hooked';
})()
"""

HOOK_ALL = r"""
(function(){
  const docs = [document];
  for (let i = 0; i < docs.length && docs.length < 25; i++) {
    try {
      docs[i].querySelectorAll('iframe').forEach(f => {
        try {
          const d = f.contentDocument;
          if (d && docs.indexOf(d) < 0) docs.push(d);
        } catch (e) {}
      });
    } catch (e) {}
  }
  for (const d of docs) {
    try { d.defaultView.eval(%HOOK%); } catch (e) {}
  }
  return docs.length;
})()
"""

SEEK = r"""
(function(){
  function find(doc, depth) {
    if (depth > 10) return null;
    try {
      for (const v of doc.querySelectorAll('video')) {
        const src = v.currentSrc || v.src || '';
        if (src.indexOf('http') === 0) return v;
      }
    } catch (e) {}
    try {
      for (const f of doc.querySelectorAll('iframe')) {
        let d = null;
        try { d = f.contentDocument; } catch (e) {}
        if (d) {
          const v = find(d, depth + 1);
          if (v) return v;
        }
      }
    } catch (e) {}
    return null;
  }
  const v = find(document, 0);
  if (!v) return JSON.stringify({ok: false});
  v.muted = true;
  try { v.playbackRate = 2; } catch (e) {}
  try { v.currentTime = Math.max(0, (v.duration || 0) - 4); } catch (e) {}
  try { v.play(); } catch (e) {}
  return JSON.stringify({
    ok: true, d: v.duration, t: v.currentTime, paused: v.paused,
    rate: v.playbackRate, src: (v.currentSrc || v.src || '').slice(0, 160),
  });
})()
"""

READ = r"""
(function(){
  return JSON.stringify(((window.top || window).__cxHits || [])
    .filter(x => String(x.u).indexOf('multimedia/log') >= 0 || x.kind === 'resp'));
})()
"""


def main() -> int:
    task_id = int(sys.argv[1]) if len(sys.argv) > 1 else 1568
    acc = AccountRepo.get(3)
    session = AccountSession(acc)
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
        time.sleep(6)
        print("hook_docs", cdp.evaluate(HOOK_ALL.replace("%HOOK%", json.dumps(HOOK))))
        print("probe", cdp.evaluate(PROBE_JS.replace("__TARGET__", json.dumps(target))))
        print("seek", cdp.evaluate(SEEK))
        time.sleep(15)
        print("hits", cdp.evaluate(READ))
        progress = session.api.get_server_progress(
            course["course_id"], course["clazz_id"])
        print("server", progress.get("done"), progress.get("total"),
              (progress.get("pending_by_kid") or {}).get(task["knowledge_id"]))
    finally:
        runner.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
