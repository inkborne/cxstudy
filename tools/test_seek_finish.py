# -*- coding: utf-8 -*-
"""验证「拖到最后一小段真实播放」能不能完成视频任务点。

思路（用户实测有效）：把 video.currentTime 设成 duration - 5，然后 play()，
让前端自己走上报链路。比 HTTP 秒刷安全，因为走的是真实播放。

    python tools/test_seek_finish.py [标题关键词]
"""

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

CLICK_JS = r"""
(function(){
  // 播放器要先点一下播放按钮才会实例化 video 元素
  function clickIn(doc, depth) {
    if (depth > 5) return '';
    try {
      for (const sel of ['.vjs-big-play-button', '.vjs-play-control',
                         '.prism-big-play-btn', '.play-btn', 'video']) {
        const el = doc.querySelector(sel);
        if (el) {
          const r = el.getBoundingClientRect();
          el.click();
          return sel + ' @' + Math.round(r.left) + ',' + Math.round(r.top);
        }
      }
    } catch (e) {}
    try {
      for (const f of doc.querySelectorAll('iframe')) {
        let d = null;
        try { d = f.contentDocument; } catch (e) { continue; }
        if (!d) continue;
        const hit = clickIn(d, depth + 1);
        if (hit) return hit;
      }
    } catch (e) {}
    return '';
  }
  const hit = clickIn(document, 0);
  return JSON.stringify({clicked: hit || '(没找到播放按钮)'});
})()
"""

SEEK_JS = r"""
(function(){
  // 视频藏在子 iframe（ananas/modules/video/index.html）里，必须递归找
  function findVideo(doc, depth) {
    if (depth > 5) return null;
    try {
      const vs = Array.from(doc.querySelectorAll('video')).filter(v => v.duration > 1);
      if (vs.length) return vs[0];
    } catch (e) {}
    try {
      for (const f of doc.querySelectorAll('iframe')) {
        let d = null;
        try { d = f.contentDocument; } catch (e) { continue; }
        if (!d) continue;
        const v = findVideo(d, depth + 1);
        if (v) return v;
      }
    } catch (e) {}
    return null;
  }
  const v = findVideo(document, 0);
  if (!v) return JSON.stringify({ok:false, why:'no video'});
  const target = Math.max(0, v.duration - 5);
  v.muted = true;
  v.currentTime = target;
  try { v.play(); } catch (e) {}
  return JSON.stringify({
    ok: true, duration: Math.round(v.duration), seekTo: Math.round(target),
    currentTime: Math.round(v.currentTime), paused: v.paused, readyState: v.readyState
  });
})()
"""

STATUS_JS = r"""
(function(){
  function findVideo(doc, depth) {
    if (depth > 5) return null;
    try {
      const vs = Array.from(doc.querySelectorAll('video')).filter(v => v.duration > 1);
      if (vs.length) return vs[0];
    } catch (e) {}
    try {
      for (const f of doc.querySelectorAll('iframe')) {
        let d = null;
        try { d = f.contentDocument; } catch (e) { continue; }
        if (!d) continue;
        const v = findVideo(d, depth + 1);
        if (v) return v;
      }
    } catch (e) {}
    return null;
  }
  const v = findVideo(document, 0);
  if (!v) return JSON.stringify({ok:false});
  return JSON.stringify({
    ok: true, t: Math.round(v.currentTime*10)/10, d: Math.round(v.duration),
    paused: v.paused, ended: v.ended, readyState: v.readyState
  });
})()
"""


def main() -> int:
    kw = sys.argv[1] if len(sys.argv) > 1 else ""
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]
    vids = [t for t in TaskRepo.list_for_course(c["id"])
            if t["task_type"] == "video" and t["status"] != "done"]
    if kw:
        vids = [t for t in vids if kw in (t["title"] or "")] or vids
    if not vids:
        print("没有待完成的视频")
        return 1
    t = vids[0]
    ex = t.get("extra") or {}
    print(f"视频: {t['title']}  {int(float(t.get('duration') or 0))}s")
    print(f"knowledge_id={t['knowledge_id']} cpi={ex.get('cpi')}\n")

    enc = s.api.get_chapter_enc(c["course_id"], c["clazz_id"], str(t["knowledge_id"]))
    url = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
           f"chapterId={t['knowledge_id']}&courseId={c['course_id']}"
           f"&clazzid={c['clazz_id']}&cpi={ex.get('cpi') or ''}&enc={enc}&mooc2=1")

    port = random.randint(9600, 9699)
    prof = tempfile.mkdtemp(prefix="cxseek_")
    proc = subprocess.Popen(
        [EDGE_CANDIDATES[0], f"--remote-debugging-port={port}",
         f"--user-data-dir={prof}", "--no-first-run", "--no-default-browser-check",
         "--mute-audio", "--disable-gpu", "--no-sandbox", "--autoplay-policy=no-user-gesture-required",
         "--window-position=40,40", "--window-size=1280,860", "about:blank"],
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
        print("等页面加载…")
        for i in range(6):
            time.sleep(3)
            st = cdp.evaluate(STATUS_JS)
            print(f"  t+{(i+1)*3}s {st}")
            try:
                d = json.loads(st or "{}")
            except ValueError:
                d = {}
            if d.get("ok") and d.get("d", 0) > 1:
                break

        # 没找到 video 就先点播放按钮（播放器懒加载）
        st = cdp.evaluate(STATUS_JS)
        if not (json.loads(st or "{}")).get("ok"):
            print("\n点播放按钮：", cdp.evaluate(CLICK_JS))
            time.sleep(4)
            print("  之后:", cdp.evaluate(STATUS_JS))

        print("\n执行拖动 + 播放：")
        print("  ", cdp.evaluate(SEEK_JS))

        print("\n观察 20 秒：")
        t0 = time.time()
        while time.time() - t0 < 20:
            time.sleep(2)
            print(f"  +{int(time.time()-t0):2}s {cdp.evaluate(STATUS_JS)}")
    finally:
        try:
            proc.terminate()
        except Exception:
            pass

    print("\n查服务端进度变化…")
    time.sleep(3)
    prog = s.api.get_server_progress(c["course_id"], c["clazz_id"])
    print(f"  服务端 {prog.get('done')}/{prog.get('total')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
