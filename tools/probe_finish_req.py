# -*- coding: utf-8 -*-
"""看清 finishJob 到底发什么请求：向所有 iframe 注入拦截后调 finishJob。"""

from __future__ import annotations

import json
import random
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

from app.browser.cdp_runner import CDP, EDGE_CANDIDATES  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

HOOK_ALL = r"""
(function(){
  const top = window.top || window;
  if (!top.__reqs) top.__reqs = [];
  function rec(kind, url, body) {
    try {
      top.__reqs.push({k: kind, u: String(url).slice(0, 460),
                       b: body ? String(body).slice(0, 400) : '',
                       w: (window.location.href || '').slice(-50)});
    } catch (e) {}
  }
  const docs = [document];
  for (let i = 0; i < docs.length && docs.length < 12; i++) {
    try {
      docs[i].querySelectorAll('iframe').forEach(f => {
        try { const d = f.contentDocument; if (d && docs.indexOf(d) < 0) docs.push(d); } catch (e) {}
      });
    } catch (e) {}
  }
  let hooked = 0;
  for (const d of docs) {
    try {
      const w = d.defaultView;
      if (!w || w.__hooked) continue;
      w.__hooked = true;
      const XO = w.XMLHttpRequest.prototype.open;
      const XS = w.XMLHttpRequest.prototype.send;
      w.XMLHttpRequest.prototype.open = function(m, u) { this.__u = u; return XO.apply(this, arguments); };
      w.XMLHttpRequest.prototype.send = function(b) { rec('xhr', this.__u, b); return XS.apply(this, arguments); };
      const F = w.fetch;
      if (F) {
        w.fetch = function(u, o) {
          rec('fetch', u && u.url ? u.url : u, o && o.body);
          return F.apply(this, arguments);
        };
      }
      if (w.navigator.sendBeacon) {
        const B = w.navigator.sendBeacon.bind(w.navigator);
        w.navigator.sendBeacon = function(u, dd) { rec('beacon', u, dd); return B(u, dd); };
      }
      hooked++;
    } catch (e) {}
  }
  return 'hooked ' + hooked + '/' + docs.length;
})()
"""

CALL = r"""
(function(){
  function findPdf(doc, depth) {
    if (depth > 5) return null;
    try {
      for (const f of doc.querySelectorAll('iframe')) {
        const s = (f.getAttribute('src') || '');
        if (s.indexOf('/pdf/') >= 0) return f;
      }
    } catch (e) {}
    try {
      for (const f of doc.querySelectorAll('iframe')) {
        let d = null; try { d = f.contentDocument; } catch (e) { continue; }
        if (!d) continue;
        const g = findPdf(d, depth + 1);
        if (g) return g;
      }
    } catch (e) {}
    return null;
  }
  const f = findPdf(document, 0);
  if (!f) return 'no pdf';
  const w = f.contentWindow;
  const out = {};
  try { out.checkBefore = typeof w.checkJobFinish === 'function' ? w.checkJobFinish() : 'n/a'; } catch (e) { out.checkBefore = 'err'; }
  try { out.hasJob = typeof w.hasJobToFinish === 'function' ? w.hasJobToFinish() : 'n/a'; } catch (e) {}
  try { out.jobToken = typeof w.jobToken === 'function' ? String(w.jobToken()).slice(0, 40) : 'n/a'; } catch (e) {}
  try { out.jobid = w.jobid; } catch (e) {}
  // 滚 panView 到底
  try {
    const pv = f.contentDocument.getElementById('panView');
    if (pv && pv.contentWindow) {
      const dd = pv.contentWindow.document;
      const el = dd.documentElement || dd.body;
      el.scrollTop = el.scrollHeight;
      out.scroll = el.scrollTop + '/' + el.scrollHeight + ' client=' + el.clientHeight;
    }
  } catch (e) { out.scroll = 'err'; }
  // 调 finishJob
  try {
    if (typeof w.finishJob === 'function') {
      const r = w.finishJob();
      out.finishResult = String(r).slice(0, 80);
    }
  } catch (e) { out.finishErr = String(e).slice(0, 100); }
  return JSON.stringify(out);
})()
"""

READ = r"""
(function(){
  const top = window.top || window;
  return JSON.stringify((top.__reqs || []).slice(-30));
})()
"""


def main() -> int:
    kid = "1238162896"    # 2.4 剪板机（刚测过，未完成）
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]
    task = [x for x in TaskRepo.list_for_course(c["id"])
            if x["task_type"] == "document" and str(x["knowledge_id"]) == kid][0]
    ex = task.get("extra") or {}
    print(f"文档: {task['title']}")

    enc = s.api.get_chapter_enc(c["course_id"], c["clazz_id"], kid)
    url = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
           f"chapterId={kid}&courseId={c['course_id']}&clazzid={c['clazz_id']}"
           f"&cpi={ex.get('cpi') or '509090398'}&enc={enc}&mooc2=1")

    port = random.randint(9600, 9699)
    prof = tempfile.mkdtemp(prefix="cxfj2_")
    proc = subprocess.Popen(
        [EDGE_CANDIDATES[0], f"--remote-debugging-port={port}",
         f"--user-data-dir={prof}", "--no-first-run", "--no-default-browser-check",
         "--mute-audio", "--disable-gpu", "--no-sandbox",
         "--window-position=40,40", "--window-size=1400,950", "about:blank"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, creationflags=0x08000000)
    try:
        cdp = CDP(port)
        cdp.attach(25)
        time.sleep(3)
        for k, v in (s.cookies() or {}).items():
            try:
                cdp.call("Network.setCookie", name=str(k), value=str(v),
                         domain=".chaoxing.com", path="/")
            except Exception:
                pass
        cdp.call("Page.navigate", url=url)
        print("等页面…")
        time.sleep(17)

        print("注入:", cdp.evaluate(HOOK_ALL))
        time.sleep(1)
        print("\n=== 调 finishJob ===")
        print(" ", cdp.evaluate(CALL))
        time.sleep(6)
        print("\n=== 捕获的请求 ===")
        reqs = json.loads(cdp.evaluate(READ) or "[]")
        for r in reqs:
            u = r.get("u", "")
            print(f"  [{r.get('k')}] {u[:230]}")
            if r.get("b"):
                print(f"       body={r['b'][:200]}")
        if not reqs:
            print("  （0 条）")

        print("\n=== 服务端 ===")
        time.sleep(4)
        prog = s.api.get_server_progress(c["course_id"], c["clazz_id"])
        print(f"  进度 {prog.get('done')}/{prog.get('total')}")
        print(f"  本章未完成: {(prog.get('pending_by_kid') or {}).get(kid)!r}")
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
