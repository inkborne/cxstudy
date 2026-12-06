# -*- coding: utf-8 -*-
"""诊断：测验章节页上作业 iframe 到底加载成什么样。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core import db  # noqa: E402

db.init_db()

from app.browser.cdp_runner import CDP, EDGE_CANDIDATES  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

JS = r"""
(function(){
  var out = [];
  function scan(doc, tag) {
    try {
      doc.querySelectorAll('iframe').forEach(function(f){
        var s = f.getAttribute('src') || f.src || '';
        var id = f.id || f.name || '';
        out.push(tag + ' id=' + id + ' src=' + s.slice(0, 160));
        try { var d = f.contentDocument; if (d) scan(d, tag + '>'); } catch (e) {}
      });
    } catch (e) {}
  }
  scan(document, 'main');
  var body = document.body ? document.body.innerText.slice(0, 200) : '';
  return JSON.stringify({frames: out, body: body});
})()
"""


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]
    t = [x for x in TaskRepo.list_for_course(c["id"]) if x["task_type"] == "quiz"][0]
    ex = t.get("extra") or {}
    enc = s.api.get_chapter_enc(c["course_id"], c["clazz_id"], t["knowledge_id"] or "")
    url = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
           f"chapterId={t['knowledge_id']}&courseId={c['course_id']}"
           f"&clazzid={c['clazz_id']}&cpi={ex.get('cpi') or ''}&enc={enc}&mooc2=1")
    print("kid:", t["knowledge_id"], "cpi:", ex.get("cpi"))

    prof = tempfile.mkdtemp(prefix="cxq3_")
    proc = subprocess.Popen(
        [EDGE_CANDIDATES[0], "--remote-debugging-port=9811",
         f"--user-data-dir={prof}", "--no-first-run", "--no-default-browser-check",
         "--mute-audio", "--disable-gpu", "--no-sandbox",
         "--window-position=40,40", "--window-size=1280,860", "about:blank"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, creationflags=0x08000000)
    try:
        cdp = CDP(9811)
        cdp.attach(25)
        time.sleep(3)
        for k, v in s.cookies().items():
            try:
                cdp.call("Network.setCookie", name=str(k), value=str(v),
                         domain=".chaoxing.com", path="/")
            except Exception:
                pass
        cdp.call("Page.navigate", url=url)
        for wait in (12, 10, 10):
            time.sleep(wait)
            data = json.loads(cdp.evaluate(JS) or "{}")
            frames = data.get("frames") or []
            print(f"\n--- iframe {len(frames)} 个 ---")
            for f in frames[:12]:
                print("  ", f)
            if any("work" in f or "HomeWork" in f for f in frames):
                break
        print("\n正文前 200:", (data.get("body") or "").replace("\n", " ")[:200])
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
