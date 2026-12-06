# -*- coding: utf-8 -*-
"""读填空题 answer{qid} 的实际格式（用页面自己的 UEditor API 填一个空）。"""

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
from app.engines.quiz import QuizSolver  # noqa: E402

JS_FILL = r"""
(function(){
  const qid = '%QID%';
  const out = {};
  const el = document.querySelector('#answer'+qid) ||
             document.querySelector('[name="answer'+qid+'"]');
  out.before = el ? el.value : '(no answer input)';
  out.inputTag = el ? el.tagName : '';
  out.inputType = el ? (el.getAttribute('type')||'') : '';

  // 用页面自己的 UEditor 实例填第 1 空
  try {
    const ed = UE.getEditor('answerEditor'+qid+'1');
    if (ed) {
      ed.ready(function(){
        ed.setContent('AAAA', false);
        ed.fireEvent('contentChange');
      });
      out.fill = 'UE ok';
    } else {
      out.fill = 'no UE instance';
    }
  } catch (e) { out.fillErr = String(e).slice(0, 100); }
  return JSON.stringify(out);
})()
"""

JS_READ = r"""
(function(){
  const qid = '%QID%';
  const el = document.querySelector('#answer'+qid) ||
             document.querySelector('[name="answer'+qid+'"]');
  return JSON.stringify({after: el ? el.value : '(none)',
                         len: el ? el.value.length : 0});
})()
"""


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]
    t = [x for x in TaskRepo.list_for_course(c["id"])
         if "模块二测验" in (x.get("title") or "")][0]
    ex = t.get("extra") or {}
    kid = str(t["knowledge_id"])

    solver = QuizSolver(s, a["id"])
    entry = solver._entry_from_browser(c, t)
    enc = s.api.get_chapter_enc(c["course_id"], c["clazz_id"], kid)
    url = ("https://mooc1.chaoxing.com/mooc-ans/work/doHomeWorkNew?"
           f"courseId={c['course_id']}&workAnswerId={entry.get('workAnswerId','')}"
           f"&workId={entry['workId']}&api=1&knowledgeid={kid}&classId={c['clazz_id']}"
           f"&oldWorkId={ex.get('workid')}&jobid=work-{ex.get('workid')}&type="
           f"&isphone=false&submit=false&enc={entry.get('enc','')}&cpi={ex.get('cpi') or ''}"
           f"&mooc2=1&skipHeader=true&originJobId=work-{ex.get('workid')}&fromType=&wMicroNodeId=0")

    port = random.randint(9900, 9980)
    prof = tempfile.mkdtemp(prefix="cxb2_")
    proc = subprocess.Popen(
        [EDGE_CANDIDATES[0], f"--remote-debugging-port={port}",
         f"--user-data-dir={prof}", "--no-first-run", "--no-default-browser-check",
         "--mute-audio", "--disable-gpu", "--no-sandbox",
         "--window-position=40,40", "--window-size=1280,900", "about:blank"],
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
        print("等 UEditor 初始化（18 秒）…")
        time.sleep(18)
        print("填前:", cdp.evaluate(JS_FILL.replace("%QID%", "406197383")))
        time.sleep(3)
        print("填后:", cdp.evaluate(JS_READ.replace("%QID%", "406197383")))
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
