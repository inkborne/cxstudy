# -*- coding: utf-8 -*-
"""在学习通页面里找「生成 enc 签名的函数」。

思路：与其硬猜 md5 拼接，不如直接调用前端自己的签名函数。
如果页面里暴露了 ``getEnc`` / ``dmEnc`` / ``__enc`` 之类的函数，
就能在页面上下文里生成合法签名，然后照样发包上报。

    set CX_DATA_DIR=dist\\data
    python tools/find_enc_fn.py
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

FIND_JS = r"""
(function(){
  function scan(win, label, depth) {
    const out = [];
    let keys = [];
    try { keys = Object.keys(win); } catch (e) { return out; }
    for (const k of keys) {
      if (!/enc|sign|token|md5/i.test(k)) continue;
      let t = '?';
      try { t = typeof win[k]; } catch (e) { t = 'err'; }
      out.push(label + '.' + k + ' : ' + t);
    }
    if (depth > 0) {
      try {
        win.document.querySelectorAll('iframe').forEach(function(f, i){
          try { out = out.concat(scan(f.contentWindow, label + '>f' + i, depth - 1)); }
          catch (e) {}
        });
      } catch (e) {}
    }
    return out;
  }
  return JSON.stringify(scan(window, 'w', 2).slice(0, 80));
})()
"""

PROBE_FN_JS = r"""
(function(){
  const found = [];
  function scan(win, label, depth) {
    let keys = [];
    try { keys = Object.keys(win); } catch (e) { return; }
    for (const k of keys) {
      if (!/enc|sign/i.test(k)) continue;
      let fn = null;
      try { fn = win[k]; } catch (e) { continue; }
      if (typeof fn === 'function') {
        let arity = -1;
        try { arity = fn.length; } catch (e) {}
        found.push({label: label + '.' + k, arity: arity,
                    src: String(fn).slice(0, 160)});
      }
    }
    if (depth > 0) {
      try {
        win.document.querySelectorAll('iframe').forEach(function(f, i){
          try { scan(f.contentWindow, label + '>f' + i, depth - 1); } catch (e) {}
        });
      } catch (e) {}
    }
  }
  scan(window, 'w', 2);
  return JSON.stringify(found.slice(0, 12), null, 1);
})()
"""


def main() -> int:
    acc = AccountRepo.list_all()[-1]
    session = AccountSession(acc)
    courses = [c for c in CourseRepo.list_for_account(acc["id"]) if "可编程" in c["name"]]
    course = courses[0]
    tasks = [t for t in TaskRepo.list_for_course(course["id"]) if t["task_type"] == "video"]
    task = tasks[0]
    enc = session.api.get_chapter_enc(course["course_id"], course["clazz_id"],
                                      task["knowledge_id"] or "")
    url = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
           f"chapterId={task['knowledge_id']}&courseId={course['course_id']}"
           f"&clazzid={course['clazz_id']}&cpi={course.get('cpi') or ''}"
           f"&enc={enc}&mooc2=1")
    print("章节:", task["title"][:40])

    prof = tempfile.mkdtemp(prefix="cxfn_")
    proc = subprocess.Popen([EDGE_CANDIDATES[0], "--remote-debugging-port=9677",
                             f"--user-data-dir={prof}", "--no-first-run",
                             "--no-default-browser-check", "--mute-audio",
                             "--disable-gpu", "--no-sandbox",
                             "--window-position=40,40", "--window-size=1280,860",
                             "about:blank"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=0x08000000)
    try:
        cdp = CDP(9677)
        cdp.attach(timeout=25)
        time.sleep(3)
        for name, value in session.cookies().items():
            try:
                cdp.call("Network.setCookie", name=str(name), value=str(value),
                         domain=".chaoxing.com", path="/")
            except Exception:
                pass
        cdp.call("Page.navigate", url=url)
        print("等待页面与播放器初始化…")
        time.sleep(18)

        print("\n=== 名字里带 enc/sign 的全局变量 ===")
        try:
            print(cdp.evaluate(FIND_JS))
        except Exception as exc:
            print("扫描失败:", str(exc)[:150])

        print("\n=== 其中是函数的（可能能直接调用） ===")
        try:
            print(cdp.evaluate(PROBE_FN_JS))
        except Exception as exc:
            print("扫描失败:", str(exc)[:150])
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
