# -*- coding: utf-8 -*-
"""诊断 iframe 编码：看 characterSet，并用 TextDecoder 按候选编码重解字节。"""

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

from app.core import db  # noqa: E402

db.init_db()

from app.browser.cdp_runner import CDP, EDGE_CANDIDATES  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

# 异步脚本：拉 iframe 原始字节，用几种编码试解码，返回可读的中文样本
JS = r"""
(async function(){
  function b64(str){ return btoa(unescape(encodeURIComponent(str))); }
  const out = {frames: [], sample: '', tried: {}};
  const docs = [document];
  for (let i = 0; i < docs.length && docs.length < 8; i++) {
    try { docs[i].querySelectorAll('iframe').forEach(f => {
      try { const d = f.contentDocument; if (d && docs.indexOf(d) < 0) docs.push(d); }
      catch (e) {}
    }); } catch (e) {}
  }
  for (const d of docs) {
    let cs = ''; try { cs = d.characterSet || ''; } catch (e) {}
    let head = ''; try { head = (d.body ? d.body.innerText : '').slice(0, 80); } catch (e) {}
    out.frames.push({charset: cs, head: b64(head)});
  }
  // 找作业 iframe 的 src，用 fetch 拿原始字节
  let src = '';
  for (const d of docs) {
    try { d.querySelectorAll('iframe').forEach(f => {
      const s = f.src || '';
      if (s.indexOf('work') >= 0 || s.indexOf('doHomeWorkNew') >= 0 || s.indexOf('api/work') >= 0) src = s;
    }); } catch (e) {}
  }
  if (src) {
    try {
      const buf = await fetch(src, {credentials: 'include'}).then(r => r.arrayBuffer());
      for (const enc of ['utf-8', 'gbk', 'gb18030', 'big5']) {
        try {
          const t = new TextDecoder(enc).decode(buf);
          const m = t.match(/【[^】]{1,10}】[^<]{0,80}/);
          out.tried[enc] = b64(m ? m[0] : t.slice(0, 120));
        } catch (e) { out.tried[enc] = 'ERR'; }
      }
      out.src = src.slice(0, 120);
    } catch (e) { out.srcErr = String(e).slice(0, 80); }
  }
  return b64(JSON.stringify(out));
})()
"""


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]
    t = [x for x in TaskRepo.list_for_course(c["id"]) if x["task_type"] == "quiz"][0]
    enc = s.api.get_chapter_enc(c["course_id"], c["clazz_id"], t["knowledge_id"] or "")
    url = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
           f"chapterId={t['knowledge_id']}&courseId={c['course_id']}"
           f"&clazzid={c['clazz_id']}&cpi={t['extra'].get('cpi') or ''}"
           f"&enc={enc}&mooc2=1")

    prof = tempfile.mkdtemp(prefix="cxqc_")
    proc = subprocess.Popen([EDGE_CANDIDATES[0], "--remote-debugging-port=9755",
                             f"--user-data-dir={prof}", "--no-first-run",
                             "--no-default-browser-check", "--mute-audio",
                             "--disable-gpu", "--no-sandbox",
                             "--window-position=40,40", "--window-size=1280,860",
                             "about:blank"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=0x08000000)
    try:
        cdp = CDP(9755)
        cdp.attach(25)
        time.sleep(3)
        for k, v in s.cookies().items():
            try:
                cdp.call("Network.setCookie", name=str(k), value=str(v),
                         domain=".chaoxing.com", path="/")
            except Exception:
                pass
        cdp.call("Page.navigate", url=url)
        time.sleep(18)

        raw = str(cdp.evaluate(JS) or "")
        data = json.loads(base64.b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8"))

        def dec(v: str) -> str:
            try:
                return base64.b64decode(v + "=" * (-len(v) % 4)).decode("utf-8")
            except Exception:
                return str(v)

        print("iframe src:", dec(data.get("src", "")))
        for i, f in enumerate(data.get("frames", [])):
            print(f"  frame{i}: charset={f.get('charset')} head={dec(f.get('head',''))[:60]}")
        print("\n按不同编码解码同一段字节：")
        for enc, v in (data.get("tried") or {}).items():
            print(f"  {enc:10} -> {dec(v)[:110]}")
        if data.get("srcErr"):
            print("fetch 失败:", data["srcErr"])
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
