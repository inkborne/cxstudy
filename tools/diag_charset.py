# -*- coding: utf-8 -*-
"""诊断题目文本乱码：看页面 charset、试转码。"""

from __future__ import annotations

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

JS_META = r"""
(function(){
  var m = document.querySelector('meta[charset]');
  var h = document.querySelector('meta[http-equiv]');
  return JSON.stringify({
    charset: document.characterSet,
    metaCharset: m ? m.getAttribute('charset') : null,
    httpEquiv: h ? h.getAttribute('content') : null
  });
})()
"""

JS_TEXT = r"""
(function(){
  var t = document.body ? document.body.innerText : '';
  return t.slice(0, 200);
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

    prof = tempfile.mkdtemp(prefix="cxq2_")
    proc = subprocess.Popen([EDGE_CANDIDATES[0], "--remote-debugging-port=9733",
                             f"--user-data-dir={prof}", "--no-first-run",
                             "--no-default-browser-check", "--mute-audio",
                             "--disable-gpu", "--no-sandbox",
                             "--window-position=40,40", "--window-size=1280,860",
                             "about:blank"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=0x08000000)
    try:
        cdp = CDP(9733)
        cdp.attach(25)
        time.sleep(3)
        for k, v in s.cookies().items():
            try:
                cdp.call("Network.setCookie", name=str(k), value=str(v),
                         domain=".chaoxing.com", path="/")
            except Exception:
                pass
        cdp.call("Page.navigate", url=url)
        time.sleep(16)

        print("meta:", cdp.evaluate(JS_META))
        txt = str(cdp.evaluate(JS_TEXT) or "")
        print("innerText:", repr(txt)[:220])

        for a_enc, b_enc in (("gbk", "utf-8"), ("utf-8", "gbk"),
                             ("latin-1", "utf-8"), ("utf-8", "latin-1")):
            try:
                fixed = txt.encode(a_enc, "ignore").decode(b_enc, "ignore")
                print(f"  {a_enc}->{b_enc}: {fixed[:120]!r}")
            except Exception as exc:
                print(f"  {a_enc}->{b_enc}: 失败 {str(exc)[:40]}")

        # 直接从 HTML 源码看 meta
        html = str(cdp.evaluate("document.documentElement.outerHTML.slice(0,800)") or "")
        print("\nHTML head:", html[:400].replace("\n", " "))
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
