# -*- coding: utf-8 -*-
"""抓 PPT 页面滚到底时真实发出的上报请求（注入拦截器）。"""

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

HOOK = r"""
(function(){
  // 拦截器要注入到**每个 iframe** 里，PPT 预览在子框架里发请求。
  // 结果统一往主文档的 window.__reqs 里塞（同域可以互访）。
  const top = window.top || window;
  if (!top.__reqs) top.__reqs = [];
  const rec = function(kind, url, body) {
    try {
      top.__reqs.push({k: kind, u: String(url).slice(0, 420),
                       b: body ? String(body).slice(0, 320) : '',
                       w: (window.location.href || '').slice(-60)});
    } catch (e) {}
  };
  if (window.__hooked) return 'already';
  window.__hooked = true;
  try {
    const XO = XMLHttpRequest.prototype.open;
    const XS = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function(m, u) { this.__u = u; return XO.apply(this, arguments); };
    XMLHttpRequest.prototype.send = function(b) { rec('xhr', this.__u, b); return XS.apply(this, arguments); };
  } catch (e) {}
  try {
    const F = window.fetch;
    if (F) {
      window.fetch = function(u, o) {
        rec('fetch', u && u.url ? u.url : u, o && o.body);
        return F.apply(this, arguments);
      };
    }
  } catch (e) {}
  try {
    if (navigator.sendBeacon) {
      const B = navigator.sendBeacon.bind(navigator);
      navigator.sendBeacon = function(u, d) { rec('beacon', u, d); return B(u, d); };
    }
  } catch (e) {}
  return 'hooked:' + (window.location.href || '').slice(-40);
})()
"""

HOOK_ALL = r"""
(function(){
  const out = [];
  const docs = [document];
  for (let i = 0; i < docs.length && docs.length < 10; i++) {
    try {
      docs[i].querySelectorAll('iframe').forEach(f => {
        try {
          const d = f.contentDocument;
          if (d && docs.indexOf(d) < 0) docs.push(d);
        } catch (e) {}
      });
    } catch (e) {}
  }
  const HOOK = %HOOK%;
  for (const d of docs) {
    try { HOOK; } catch (e) {}
  }
  return 'docs=' + docs.length;
})()
"""

READ = r"""
(function(){
  const top = window.top || window;
  return JSON.stringify((top.__reqs || []).slice(-40));
})()
"""

SCROLL = r"""
(function(){
  let n = 0;
  // 页面内所有可滚动容器都往下推
  const docs = [document];
  for (let i = 0; i < docs.length && docs.length < 8; i++) {
    try { docs[i].querySelectorAll('iframe').forEach(f => {
      try { const d = f.contentDocument; if (d && docs.indexOf(d) < 0) docs.push(d); } catch (e) {}
    }); } catch (e) {}
  }
  for (const d of docs) {
    try {
      const els = [d.scrollingElement, d.documentElement, d.body,
                   ...d.querySelectorAll('div,section,main')];
      for (const el of els) {
        if (!el) continue;
        if (el.scrollHeight > el.clientHeight + 50) {
          el.scrollTop = el.scrollHeight;
          n++;
        }
      }
      d.dispatchEvent(new Event('scroll', {bubbles: true}));
    } catch (e) {}
  }
  return 'scrolled ' + n + ' containers';
})()
"""


def main() -> int:
    kid = sys.argv[1] if len(sys.argv) > 1 else "1238162908"    # 1.2 的 PPT（已完成）
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]
    t = [x for x in TaskRepo.list_for_course(c["id"])
         if x["task_type"] == "document" and str(x["knowledge_id"]) == kid]
    if not t:
        print("该章节没有 document")
        return 1
    task = t[0]
    ex = task.get("extra") or {}
    print(f"文档: {task['title']}  kid={kid}")
    print(f"  object_id={task.get('object_id')} jobid={ex.get('workid') or task.get('job_id')}")

    enc = s.api.get_chapter_enc(c["course_id"], c["clazz_id"], kid)
    url = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
           f"chapterId={kid}&courseId={c['course_id']}&clazzid={c['clazz_id']}"
           f"&cpi={ex.get('cpi') or '509090398'}&enc={enc}&mooc2=1")

    port = random.randint(9600, 9699)
    prof = tempfile.mkdtemp(prefix="cxdoc_")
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
        time.sleep(14)

        # 主文档先注一次，之后每轮滚动前再给新出现的 iframe 补注
        print("注入拦截:", cdp.evaluate(HOOK))
        time.sleep(1)

        for i in range(6):
            print(f"  第{i+1}次滚动: {cdp.evaluate(SCROLL)}")
            time.sleep(2.5)
            cdp.evaluate(HOOK_ALL.replace("%HOOK%", HOOK))

        reqs = json.loads(cdp.evaluate(READ) or "[]")
        print(f"\n=== 共捕获 {len(reqs)} 条请求 ===")
        for r in reqs:
            u = r.get("u", "")
            if any(k in u for k in ("multimedia", "log", "report", "study", "doc",
                                    "progress", "record")) or r.get("b"):
                print(f"  [{r.get('k')}] {u[:200]}")
                if r.get("b"):
                    print(f"        body={r['b'][:180]}")
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
