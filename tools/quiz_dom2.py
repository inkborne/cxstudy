# -*- coding: utf-8 -*-
"""方案 B：浏览器拉题目，用 base64 传回绕过中文乱码。

之前直接返回 JSON 字符串，几 KB 的中文经过 CDP 传输后会被拆错字节
（"创新是科学" → "岺新是睋科峧"）。改成在页面里先把 UTF-8 编成 base64，
Python 侧再解码，就绕开了这个编码环节。
"""

from __future__ import annotations

import base64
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

QUIZ_JS = r"""
(function(){
  const docs = [document];
  for (let i = 0; i < docs.length && docs.length < 12; i++) {
    try { docs[i].querySelectorAll('iframe').forEach(f => {
      try { const d = f.contentDocument; if (d && docs.indexOf(d) < 0) docs.push(d); }
      catch (e) {}
    }); } catch (e) {}
  }
  const out = {frames: docs.length, questions: [], note: ''};
  for (const d of docs) {
    let qs = [];
    try { qs = d.querySelectorAll('.TiMu'); } catch (e) {}
    if (!qs.length) { try { qs = d.querySelectorAll('.questionLi, .Zy_TItle'); } catch (e) {} }
    for (const q of qs) {
      let html = '';
      try { html = q.outerHTML || ''; } catch (e) {}
      if (!html) continue;
      const typ = (html.match(/【([^】]+)】/) || [])[1] || '';
      const text = html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 600);
      const opts = [];
      try {
        q.querySelectorAll('.answerList li, li').forEach(li => {
          const t = ((li.outerHTML || '').replace(/<[^>]+>/g, ' ') || '')
                      .replace(/\s+/g, ' ').trim();
          if (t && t.length < 120) opts.push(t);
        });
      } catch (e) {}
      const fields = [];
      try {
        q.querySelectorAll('input').forEach(inp => {
          fields.push({name: inp.name || '', type: inp.type || '', value: inp.value || ''});
        });
      } catch (e) {}
      out.questions.push({type: typ, text: text, options: opts.slice(0, 10),
                          fields: fields.slice(0, 6)});
      if (out.questions.length >= 20) break;
    }
    if (out.questions.length) break;
  }
  try { out.note = (document.body ? document.body.innerText.slice(0, 100) : ''); } catch (e) {}
  // UTF-8 -> base64，避开 CDP 传输中文时的截断
  const s = JSON.stringify(out);
  return btoa(unescape(encodeURIComponent(s)));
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
    enc = s.api.get_chapter_enc(c["course_id"], c["clazz_id"], t["knowledge_id"] or "")
    url = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
           f"chapterId={t['knowledge_id']}&courseId={c['course_id']}"
           f"&clazzid={c['clazz_id']}&cpi={t['extra'].get('cpi') or ''}"
           f"&enc={enc}&mooc2=1")
    print(f"测验={t['title']} chapter_ref={t.get('chapter_ref')}")

    prof = tempfile.mkdtemp(prefix="cxqb_")
    proc = subprocess.Popen([EDGE_CANDIDATES[0], "--remote-debugging-port=9744",
                             f"--user-data-dir={prof}", "--no-first-run",
                             "--no-default-browser-check", "--mute-audio",
                             "--disable-gpu", "--no-sandbox",
                             "--window-position=40,40", "--window-size=1280,860",
                             "about:blank"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=0x08000000)
    try:
        cdp = CDP(9744)
        cdp.attach(25)
        time.sleep(3)
        for k, v in s.cookies().items():
            try:
                cdp.call("Network.setCookie", name=str(k), value=str(v),
                         domain=".chaoxing.com", path="/")
            except Exception:
                pass
        cdp.call("Page.navigate", url=url)
        print("等待作业 iframe…")
        time.sleep(18)

        raw = str(cdp.evaluate(QUIZ_JS) or "")
        try:
            text = base64.b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8")
            data = json.loads(text)
        except Exception as exc:
            print("解码失败:", str(exc)[:120], "raw 前 80:", raw[:80])
            return 1

        print(f"\niframe={data.get('frames')} 题目={len(data.get('questions') or [])}")
        for i, q in enumerate((data.get("questions") or [])[:10], 1):
            print(f"\n--- 第 {i} 题 [{q.get('type')}] ---")
            print("  ", q["text"][:220])
            for o in q.get("options", [])[:6]:
                print("     -", o[:80])
            for f in q.get("fields", []):
                print("     field:", f)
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
