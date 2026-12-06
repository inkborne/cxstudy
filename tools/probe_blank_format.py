# -*- coding: utf-8 -*-
"""在真实页面上填一个填空题，读 answer{qid} 的实际格式。

学习通填空题是 UEditor 富文本，靠 contentChange 事件回写 answer{qid}。
这里直接往编辑器的 body 里塞内容并触发事件，然后读 hidden input 的值。
"""

from __future__ import annotations

import json
import random
import re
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

FILL_JS = r"""
(function(){
  const out = {found: [], answerBefore: {}, };
  // 找所有填空编辑器：UEditor 会在 iframe 里放 body
  const qids = [];
  document.querySelectorAll('.blankItemDiv').forEach(function(div){
    const ta = div.querySelector('textarea[name^="answerEditor"]');
    if (!ta) return;
    const id = ta.getAttribute('name').replace('answerEditor','');
    qids.push(id);
  });
  out.found = qids.slice(0, 8);

  // 记录填之前 answer{...} 的值
  qids.slice(0,3).forEach(function(suffix){
    const qid = suffix.slice(0, -1);
    const el = document.querySelector('#answer' + qid) ||
               document.querySelector('[name="answer' + qid + '"]');
    if (el) out.answerBefore[qid] = el.value;
  });

  // 往第一个空的编辑器里塞字
  const firstSuffix = qids[0];
  if (firstSuffix) {
    const ed = window.UE && UE.getEditor('answerEditor' + firstSuffix);
    if (ed) {
      try { ed.setContent('测试答案一', false); } catch(e) {}
    } else {
      const ta = document.querySelector('textarea[name="answerEditor' + firstSuffix + '"]');
      const wrap = ta && ta.parentElement;
      const ifr = wrap && wrap.querySelector('iframe');
      try {
        const b = ifr.contentDocument.body;
        b.innerHTML = '测试答案一';
        b.dispatchEvent(new Event('input', {bubbles:true}));
      } catch(e) {}
    }
  }

  // 填完再读一次
  out.answerAfter = {};
  const qid0 = firstSuffix ? firstSuffix.slice(0, -1) : '';
  if (qid0) {
    const el = document.querySelector('#answer' + qid0) ||
               document.querySelector('[name="answer' + qid0 + '"]');
    if (el) out.answerAfter[qid0] = el.value;
  }
  out.qid0 = qid0;
  // 顺便列出该题相关的所有 input
  if (qid0) {
    out.inputs = [];
    document.querySelectorAll('[name*="' + qid0 + '"]').forEach(function(el){
      out.inputs.push({name: el.getAttribute('name'), value: (el.value||'').slice(0,60), tag: el.tagName});
    });
  }
  return JSON.stringify(out);
})()
"""


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]
    t = [x for x in TaskRepo.list_for_course(c["id"]) if "模块二测验" in (x.get("title") or "")][0]
    ex = t.get("extra") or {}

    from app.engines.quiz import QuizSolver

    solver = QuizSolver(s, a["id"])
    entry = solver._entry_from_browser(c, t)
    print("入口:", entry)

    kid = str(t["knowledge_id"])
    enc = s.api.get_chapter_enc(c["course_id"], c["clazz_id"], kid)
    url = ("https://mooc1.chaoxing.com/mooc-ans/work/doHomeWorkNew?"
           f"courseId={c['course_id']}&workAnswerId={entry.get('workAnswerId','')}"
           f"&workId={entry['workId']}&api=1&knowledgeid={kid}&classId={c['clazz_id']}"
           f"&oldWorkId={ex.get('workid')}&jobid=work-{ex.get('workid')}&type="
           f"&isphone=false&submit=false&enc={entry.get('enc','')}&cpi={ex.get('cpi') or ''}"
           f"&mooc2=1&skipHeader=true&originJobId=work-{ex.get('workid')}&fromType=&wMicroNodeId=0")

    port = random.randint(9900, 9980)
    prof = tempfile.mkdtemp(prefix="cxblank_")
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
        print("等 UEditor 初始化（15 秒）…")
        time.sleep(15)
        res = cdp.evaluate(FILL_JS)
        print("\n=== 结果 ===")
        try:
            data = json.loads(res)
            print(json.dumps(data, ensure_ascii=False, indent=1)[:1800])
        except ValueError:
            print(res)
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
