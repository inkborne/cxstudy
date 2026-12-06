# -*- coding: utf-8 -*-
"""查 PPT 预览 iframe 的内部结构：页数、当前页、有没有「已看完」按钮。"""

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
  const out = {frames: [], marks: [], buttons: []};
  function scan(doc, depth, tag) {
    if (depth > 5) return;
    try {
      const fs = doc.querySelectorAll('iframe');
      for (const f of fs) {
        const src = (f.getAttribute('src') || '').slice(0, 110);
        let nodes = 0, hasDoc = false;
        try {
          const d = f.contentDocument;
          if (d) { hasDoc = true; nodes = d.querySelectorAll('*').length; }
        } catch (e) {}
        out.frames.push({tag: tag, src: src, nodes: nodes, ok: hasDoc});
        if (hasDoc) {
          try { scan(f.contentDocument, depth + 1, tag + '>'); } catch (e) {}
        }
      }
    } catch (e) {}
    // 目录完成标记
    try {
      doc.querySelectorAll('.posCatalog_select, .posCatalog_level li').forEach(function(el){
        const cls = el.className || '';
        const txt = (el.innerText || '').replace(/\s+/g, ' ').slice(0, 34);
        if (/finish|complete|done|ok|green|cur/.test(cls) || /✓|√/.test(txt)) {
          out.marks.push({txt: txt, cls: String(cls).slice(0, 60)});
        }
      });
    } catch (e) {}
    // 可见按钮
    try {
      doc.querySelectorAll('button, a, .btn, span[onclick]').forEach(function(el){
        const t = (el.innerText || '').trim().slice(0, 16);
        if (t && /完成|已看|读完|标记|确定|下一页/.test(t)) {
          out.buttons.push({txt: t, cls: String(el.className || '').slice(0, 40)});
        }
      });
    } catch (e) {}
  }
  scan(document, 0, 'main');
  out.title = (document.title || '').slice(0, 60);
  return JSON.stringify(out);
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
    print(f"文档: {task['title']}  状态={task['status']}")

    enc = s.api.get_chapter_enc(c["course_id"], c["clazz_id"], kid)
    url = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
           f"chapterId={kid}&courseId={c['course_id']}&clazzid={c['clazz_id']}"
           f"&cpi={ex.get('cpi') or '509090398'}&enc={enc}&mooc2=1")

    port = random.randint(9600, 9699)
    prof = tempfile.mkdtemp(prefix="cxppt_")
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
        time.sleep(16)
        data = json.loads(cdp.evaluate(PROBE) or "{}")
        print(f"\n标题: {data.get('title')}")
        print(f"\n=== iframe {len(data.get('frames', []))} 个 ===")
        for f in data.get("frames", [])[:14]:
            print(f"  [{f['tag']}] nodes={f['nodes']:5} ok={f['ok']}  {f['src']}")
        print(f"\n=== 目录完成标记 {len(data.get('marks', []))} 个 ===")
        for m in data.get("marks", [])[:10]:
            print(f"  {m['txt']!r}  cls={m['cls']}")
        print(f"\n=== 相关按钮 {len(data.get('buttons', []))} 个 ===")
        for b in data.get("buttons", [])[:10]:
            print(f"  {b['txt']!r}  cls={b['cls']}")
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
