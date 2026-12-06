# -*- coding: utf-8 -*-
"""方案 B 第一步：用真实浏览器打开测验章节，把题目拉出来。

思路：浏览器里 JS 会自己算 enc/utenc，我们不碰混淆代码，
只负责导航 + 从 DOM 里把「题干 / 题型 / 选项」抓出来。

    set CX_DATA_DIR=dist\\data
    python tools/quiz_dom.py [chapter_ref]
"""

from __future__ import annotations

import json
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

# 抓题干/选项：学习通作业页的结构
QUIZ_JS = r"""
(function(){
  const docs = [document];
  for (let i = 0; i < docs.length && docs.length < 12; i++) {
    try { docs[i].querySelectorAll('iframe').forEach(f => {
      try { const d = f.contentDocument; if (d && docs.indexOf(d) < 0) docs.push(d); }
      catch (e) {}
    }); } catch (e) {}
  }
  const out = {frames: docs.length, questions: [], raw: ''};
  for (const d of docs) {
    let qs = [];
    try { qs = d.querySelectorAll('.TiMu, .questionLi, .Zy_TItle'); } catch (e) {}
    for (const q of qs) {
      let text = '';
      // 用 outerHTML 去标签，而不是 innerText：iframe 里取 innerText 拿到的
      // 中文是乱码（"创新是科学" → "岺新是睋科峧"），HTML 源码里的中文正常
      try {
        text = (q.outerHTML || '').replace(/<[^>]+>/g, ' ')
                 .replace(/\s+/g, ' ').trim().slice(0, 400);
      } catch (e) {}
      if (!text) continue;
      const opts = [];
      try {
        q.querySelectorAll('li, .answerList li, label').forEach(li => {
          const t = ((li.outerHTML || '').replace(/<[^>]+>/g, ' ') || '')
                      .replace(/\s+/g, ' ').trim();
          if (t && t.length < 120) opts.push(t);
        });
      } catch (e) {}
      const inputs = [];
      try {
        q.querySelectorAll('input').forEach(inp => {
          inputs.push({type: inp.type, name: inp.name, value: inp.value});
        });
      } catch (e) {}
      out.questions.push({text: text, options: opts.slice(0, 8), inputs: inputs.slice(0, 8)});
      if (out.questions.length >= 15) break;
    }
    if (out.questions.length) break;
  }
  try { out.raw = (document.body ? document.body.innerText.slice(0, 600) : ''); } catch (e) {}
  return JSON.stringify(out);
})()
"""


def main() -> int:
    want_ch = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]
    qs = [t for t in TaskRepo.list_for_course(c["id"]) if t["task_type"] == "quiz"]
    if want_ch:
        scoped = [t for t in qs if t.get("chapter_ref") == want_ch]
        if scoped:
            qs = scoped
    t = qs[0]
    print(f"测验={t['title']} kid={t['knowledge_id']} chapter_ref={t.get('chapter_ref')}")

    url = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
           f"chapterId={t['knowledge_id']}&courseId={c['course_id']}"
           f"&clazzid={c['clazz_id']}&cpi={t['extra'].get('cpi') or ''}"
           f"&enc={s.api.get_chapter_enc(c['course_id'], c['clazz_id'], t['knowledge_id'] or '')}"
           f"&mooc2=1")
    print("打开:", url[:140])

    prof = tempfile.mkdtemp(prefix="cxquiz_")
    proc = subprocess.Popen([EDGE_CANDIDATES[0], "--remote-debugging-port=9722",
                             f"--user-data-dir={prof}", "--no-first-run",
                             "--no-default-browser-check", "--mute-audio",
                             "--disable-gpu", "--no-sandbox",
                             "--window-position=40,40", "--window-size=1280,860",
                             "about:blank"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=0x08000000)
    try:
        cdp = CDP(9722)
        cdp.attach(timeout=25)
        time.sleep(3)
        for name, value in s.cookies().items():
            try:
                cdp.call("Network.setCookie", name=str(name), value=str(value),
                         domain=".chaoxing.com", path="/")
            except Exception:
                pass
        cdp.call("Page.navigate", url=url)
        print("等待作业 iframe 加载…")
        time.sleep(18)

        data = json.loads(cdp.evaluate(QUIZ_JS) or "{}")
        print(f"\niframe 数={data.get('frames')} 题目节点={len(data.get('questions') or [])}")
        for i, q in enumerate((data.get("questions") or [])[:8], 1):
            print(f"\n--- 第 {i} 题 ---")
            print("  ", q["text"][:200].replace("\n", " | "))
            for o in q.get("options", []):
                print("     -", o[:90])
            if q.get("inputs"):
                print("     inputs:", q["inputs"][:4])
        if not data.get("questions"):
            print("\n页面文字前 600 字：")
            print(data.get("raw"))
        (ROOT / "_quiz_dom.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        print("\n已存 _quiz_dom.json")
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())

