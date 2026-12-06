# -*- coding: utf-8 -*-
"""钻进 PDF 模块 iframe，看页码/翻页/完成逻辑。"""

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

PROBE = r"""
(function(){
  const out = {pdf: null, texts: [], vars: {}, scriptUrls: []};
  // 找 pdf 模块 iframe
  function findPdf(doc, depth) {
    if (depth > 5) return null;
    try {
      for (const f of doc.querySelectorAll('iframe')) {
        const s = (f.getAttribute('src') || '');
        if (s.indexOf('/pdf/') >= 0 || s.indexOf('modules/pdf') >= 0) return f;
      }
    } catch (e) {}
    try {
      for (const f of doc.querySelectorAll('iframe')) {
        let d = null; try { d = f.contentDocument; } catch (e) { continue; }
        if (!d) continue;
        const got = findPdf(d, depth + 1);
        if (got) return got;
      }
    } catch (e) {}
    return null;
  }
  const f = findPdf(document, 0);
  if (!f) { out.pdf = '(not found)'; return JSON.stringify(out); }
  let d = null;
  try { d = f.contentDocument; } catch (e) {}
  if (!d) { out.pdf = '(no access)'; return JSON.stringify(out); }
  out.pdf = (f.getAttribute('src') || '').slice(0, 100);

  // 页面上所有短文本
  try {
    const all = d.querySelectorAll('span,div,a,button,li');
    const seen = new Set();
    for (const el of all) {
      const t = (el.innerText || '').trim();
      if (!t || t.length > 14 || seen.has(t)) continue;
      seen.add(t);
      out.texts.push({t: t, cls: String(el.className || '').slice(0, 34),
                      id: el.id || ''});
      if (out.texts.length > 40) break;
    }
  } catch (e) {}

  // 全局变量里找页码/总数
  try {
    for (const k of Object.keys(window)) {
      if (/page|total|slide|num|cur/i.test(k)) {
        try {
          const v = window[k];
          if (typeof v === 'number' || typeof v === 'string') out.vars[k] = String(v).slice(0, 40);
        } catch (e) {}
      }
    }
    for (const k of Object.keys(d.defaultView || {})) {
      if (/page|total|slide/i.test(k)) {
        try {
          const v = (d.defaultView || {})[k];
          if (typeof v === 'number' || typeof v === 'string') out.vars['w.' + k] = String(v).slice(0, 40);
        } catch (e) {}
      }
    }
  } catch (e) {}

  try {
    d.querySelectorAll('script[src]').forEach(function(s){
      out.scriptUrls.push(String(s.getAttribute('src')).slice(0, 100));
    });
  } catch (e) {}
  return JSON.stringify(out);
})()
"""

DEEP = r"""
(function(){
  // 打印 PDF iframe 里的 body HTML 骨架（去掉长文本）
  function findPdf(doc, depth) {
    if (depth > 5) return null;
    for (const f of doc.querySelectorAll('iframe')) {
      const s = (f.getAttribute('src') || '');
      if (s.indexOf('/pdf/') >= 0) return f;
      try {
        const d = f.contentDocument;
        if (d) { const g = findPdf(d, depth + 1); if (g) return g; }
      } catch (e) {}
    }
    return null;
  }
  const f = findPdf(document, 0);
  if (!f) return '(no pdf iframe)';
  let d = null; try { d = f.contentDocument; } catch (e) { return '(no access)'; }
  const html = d.body ? d.body.innerHTML : '';
  return html.replace(/\s+/g, ' ').slice(0, 2200);
})()
"""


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
    prof = tempfile.mkdtemp(prefix="cxpdf_")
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
        data = json.loads(cdp.evaluate(PROBE) or "{}")
        print(f"\npdf iframe: {data.get('pdf')}")
        print(f"\n=== 短文本（{len(data.get('texts', []))}）===")
        for t in data.get("texts", [])[:24]:
            print(f"  {t['t']!r:20} cls={t['cls']:26} id={t['id']}")
        print(f"\n=== 全局变量 ===")
        for k, v in list(data.get("vars", {}).items())[:14]:
            print(f"  {k} = {v}")
        print(f"\n=== script ===")
        for s2 in data.get("scriptUrls", [])[:8]:
            print("  ", s2)
        print("\n=== PDF body 骨架 ===")
        print(cdp.evaluate(DEEP)[:1600])
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
