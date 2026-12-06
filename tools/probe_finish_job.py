# -*- coding: utf-8 -*-
"""查 PDF 模块的 unMaskAndFinishJob / bindScroll 实现，看完成是怎么上报的。"""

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

FIND = r"""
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
"""

GET_FN = r"""
(function(){
  __FIND__
  const f = findPdf(document, 0);
  if (!f) return JSON.stringify({err: 'no pdf iframe'});
  let w = null;
  try { w = f.contentWindow; } catch (e) { return JSON.stringify({err: 'no window'}); }
  const out = {fns: [], marks: []};
  for (const k of Object.keys(w)) {
    if (/finish|complete|job|scroll|progress|report|mask/i.test(k)) {
      try {
        const v = w[k];
        if (typeof v === 'function') out.fns.push({name: k, src: String(v).replace(/\s+/g,' ').slice(0, 300)});
        else if (typeof v === 'string' || typeof v === 'number') out.marks.push({name: k, val: String(v).slice(0, 60)});
      } catch (e) {}
    }
  }
  try { out.html = (f.contentDocument.body.innerHTML || '').replace(/\s+/g,' ').slice(0, 600); } catch (e) {}
  return JSON.stringify(out);
})()
""".replace("__FIND__", FIND)

CALL_FINISH = r"""
(function(){
  __FIND__
  const f = findPdf(document, 0);
  if (!f) return 'no pdf iframe';
  const w = f.contentWindow;
  const tried = [];
  for (const name of ['unMaskAndFinishJob', 'finishJob', 'finishDocumentJob',
                      'completeJob', 'reportFinish']) {
    try {
      if (typeof w[name] === 'function') {
        w[name]();
        tried.push(name + '()');
      }
    } catch (e) { tried.push(name + ' ERR ' + String(e).slice(0, 60)); }
  }
  return tried.join(' | ') || 'none found';
})()
""".replace("__FIND__", FIND)

CALL_SCROLL = r"""
(function(){
  __FIND__
  const f = findPdf(document, 0);
  if (!f) return 'no pdf iframe';
  const w = f.contentWindow;
  const tried = [];
  try { if (typeof w.bindScroll === 'function') { w.bindScroll(); tried.push('bindScroll()'); } } catch (e) {}
  // 滚到底 + 触发 scroll 事件
  try {
    const d = f.contentDocument;
    const els = [d.scrollingElement, d.documentElement, d.body];
    d.querySelectorAll('div,iframe').forEach(function(el){ els.push(el); });
    for (const el of els) {
      if (!el) continue;
      if (el.scrollHeight > el.clientHeight + 20) { el.scrollTop = el.scrollHeight; }
    }
    w.dispatchEvent(new Event('scroll', {bubbles: true}));
    tried.push('scrolled');
  } catch (e) {}
  return tried.join(' | ');
})()
""".replace("__FIND__", FIND)


def main() -> int:
    kid = sys.argv[1] if len(sys.argv) > 1 else "1238162908"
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
    prof = tempfile.mkdtemp(prefix="cxfin_")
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

        info = json.loads(cdp.evaluate(GET_FN) or "{}")
        print("\n=== PDF 模块里的相关函数 ===")
        for fn in info.get("fns", [])[:14]:
            print(f"  {fn['name']}: {fn['src'][:200]}")
        print("\n=== 相关变量 ===")
        for m in info.get("marks", [])[:14]:
            print(f"  {m['name']} = {m['val']}")

        print("\n=== 调用 bindScroll + 滚到底 ===")
        print(" ", cdp.evaluate(CALL_SCROLL))
        time.sleep(3)
        print("\n=== 调用 finish 系列 ===")
        print(" ", cdp.evaluate(CALL_FINISH))
        time.sleep(4)

        print("\n=== 查服务端是否记账 ===")
        prog = s.api.get_server_progress(c["course_id"], c["clazz_id"])
        print(f"  课程进度: {prog.get('done')}/{prog.get('total')}")
        pending = (prog.get("pending_by_kid") or {}).get(kid)
        print(f"  本章未完成数: {pending!r}（None=已完成或没数据）")
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
