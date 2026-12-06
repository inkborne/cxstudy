# -*- coding: utf-8 -*-
"""查章节页左侧目录里怎么切换同一章节的多个作业。"""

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

JS = r"""
(function(){
  const out = {frames: [], items: [], byJob: {}};
  document.querySelectorAll('iframe').forEach(function(f){
    out.frames.push((f.getAttribute('src')||'').slice(0, 120));
  });
  // 目录里所有可点项（带 data 属性 / onclick）
  const sels = ['#chapterList li', '.posCatalog_select', '.chapter_item',
                '[data-id]', '.catalog_points li', '.posCatalog li'];
  for (const sel of sels) {
    const els = document.querySelectorAll(sel);
    if (!els.length) continue;
    out.items.push({sel: sel, n: els.length});
    Array.from(els).slice(0, 6).forEach(function(el){
      out.items.push({
        sel: sel,
        text: (el.innerText || '').replace(/\s+/g, ' ').slice(0, 40),
        data: el.getAttribute('data') || el.getAttribute('data-id') || el.getAttribute('id') || '',
        onclick: (el.getAttribute('onclick') || '').slice(0, 60)
      });
    });
    break;
  }
  // 找所有含 jobid 的链接
  document.querySelectorAll('a[href*="jobid"], [onclick*="jobid"]').forEach(function(a){
    const s = (a.getAttribute('href') || '') + ' ' + (a.getAttribute('onclick') || '');
    out.byJob[(a.innerText||'').slice(0,20)] = s.slice(0, 120);
  });
  out.title = (document.title || '').slice(0, 60);
  return JSON.stringify(out);
})()
"""


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]
    t = [x for x in TaskRepo.list_for_course(c["id"]) if (x.get("title") or "") == "任务1.2"][0]
    ex = t.get("extra") or {}
    print(f"任务1.2  workid={ex.get('workid')}  kid={t['knowledge_id']}")

    kid = str(t["knowledge_id"])
    enc = s.api.get_chapter_enc(c["course_id"], c["clazz_id"], kid)
    url = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
           f"chapterId={kid}&courseId={c['course_id']}&clazzid={c['clazz_id']}"
           f"&cpi={ex.get('cpi') or ''}&enc={enc}&mooc2=1")

    port = random.randint(9600, 9699)
    prof = tempfile.mkdtemp(prefix="cxnv_")
    proc = subprocess.Popen(
        [EDGE_CANDIDATES[0], f"--remote-debugging-port={port}",
         f"--user-data-dir={prof}", "--no-first-run", "--no-default-browser-check",
         "--mute-audio", "--disable-gpu", "--no-sandbox",
         "--window-position=40,40", "--window-size=1400,900", "about:blank"],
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
        time.sleep(18)
        res = cdp.evaluate(JS)
        try:
            data = json.loads(res)
            print("\n=== iframe ===")
            for f in data.get("frames", [])[:8]:
                print("  ", f)
            print("\n=== 目录项 ===")
            for it in data.get("items", [])[:12]:
                print("  ", json.dumps(it, ensure_ascii=False)[:160])
            print("\n=== 含 jobid 的链接 ===")
            for k2, v2 in list(data.get("byJob", {}).items())[:8]:
                print(f"  {k2!r}: {v2}")
        except ValueError:
            print(res[:800])
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
