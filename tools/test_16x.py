# -*- coding: utf-8 -*-
"""测 16 倍速播放：看 playbackRate 能不能设上去，playTime 会不会正常累积。

    python tools/test_16x.py [标题关键词]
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

FIND = r"""
function find(doc, depth) {
  if (depth > 5) return null;
  try {
    const vs = Array.from(doc.querySelectorAll('video')).filter(v => v.duration > 1);
    if (vs.length) return vs[0];
  } catch (e) {}
  try {
    for (const f of doc.querySelectorAll('iframe')) {
      let d = null; try { d = f.contentDocument; } catch (e) { continue; }
      if (!d) continue;
      const v = find(d, depth + 1); if (v) return v;
    }
  } catch (e) {}
  return null;
}
"""

PROBE = r"""(function(){
  __FIND__
  const v = find(document, 0);
  if (!v) return JSON.stringify({ok:false});
  return JSON.stringify({
    ok:true, cur: Math.round(v.currentTime*10)/10, dur: Math.round(v.duration),
    rate: v.playbackRate, paused: v.paused, ended: !!v.ended, ready: v.readyState
  });
})()""".replace("__FIND__", FIND)

SET_RATE = r"""(function(){
  __FIND__
  const v = find(document, 0);
  if (!v) return JSON.stringify({ok:false});
  try { v.playbackRate = __RATE__; } catch(e) { return JSON.stringify({ok:false, err:String(e)}); }
  v.muted = true;
  try { v.play(); } catch(e) {}
  return JSON.stringify({ok:true, rate: v.playbackRate});
})()""".replace("__FIND__", FIND)

CLICK = r"""(function(){
  for (const sel of ['.vjs-big-play-button','.vjs-play-control','.prism-big-play-btn','video']) {
    const el = document.querySelector(sel);
    if (el) { el.click(); return JSON.stringify({clicked: sel}); }
  }
  return JSON.stringify({clicked: ''});
})()"""


def main() -> int:
    rate = float(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].replace(".", "").isdigit() else 16.0
    kw = sys.argv[2] if len(sys.argv) > 2 else ""
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]

    # 找一个服务端还没完成（playTime 不够）的视频
    target = None
    seen = set()
    for t in TaskRepo.list_for_course(c["id"], pending_only=True):
        if t["task_type"] != "video":
            continue
        kid = str(t.get("knowledge_id") or "")
        if kid in seen:
            continue
        seen.add(kid)
        cards = s.api.get_cards(c["course_id"], c["clazz_id"], kid, num=0)
        for x in (cards.get("tasks") or []):
            if str(x.get("job_id")) == str(t.get("job_id")) and not x.get("filed"):
                target = t
                break
        if target:
            break
    if kw:
        hits = [t for t in TaskRepo.list_for_course(c["id"], pending_only=True)
                if t["task_type"] == "video" and kw in (t["title"] or "")]
        if hits:
            target = hits[0]
    if not target:
        print("没有未完成的视频了")
        return 0

    ex = target.get("extra") or {}
    dur = int(float(target.get("duration") or 0))
    print(f"视频: {target['title']}  {dur}s  →  {rate:g}x 预计 {dur/rate:.0f}s")
    print(f"job_id={target['job_id']} kid={target['knowledge_id']}\n")

    enc = s.api.get_chapter_enc(c["course_id"], c["clazz_id"], str(target["knowledge_id"]))
    url = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
           f"chapterId={target['knowledge_id']}&courseId={c['course_id']}"
           f"&clazzid={c['clazz_id']}&cpi={ex.get('cpi') or ''}&enc={enc}&mooc2=1")

    port = random.randint(9700, 9799)
    prof = tempfile.mkdtemp(prefix="cx16x_")
    proc = subprocess.Popen(
        [EDGE_CANDIDATES[0], f"--remote-debugging-port={port}",
         f"--user-data-dir={prof}", "--no-first-run", "--no-default-browser-check",
         "--mute-audio", "--disable-gpu", "--no-sandbox",
         "--autoplay-policy=no-user-gesture-required",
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
        print("等页面…")
        for i in range(6):
            time.sleep(3)
            st = cdp.evaluate(PROBE)
            print(f"  t+{(i+1)*3}s {st}")
            if json.loads(st or "{}").get("ok"):
                break

        if not json.loads(cdp.evaluate(PROBE) or "{}").get("ok"):
            print("点播放按钮：", cdp.evaluate(CLICK))
            time.sleep(3)

        print("\n设倍速：", cdp.evaluate(SET_RATE.replace("__RATE__", str(rate))))
        print("\n观察（每 2 秒一次，最多 90 秒）：")
        t0 = time.time()
        last = 0.0
        while time.time() - t0 < 90:
            time.sleep(2)
            st = json.loads(cdp.evaluate(PROBE) or "{}")
            cur = float(st.get("cur") or 0)
            print(f"  +{int(time.time()-t0):2}s cur={cur:6.1f}/{st.get('dur')} "
                  f"rate={st.get('rate')} paused={st.get('paused')} ended={st.get('ended')}")
            if st.get("ended") or (st.get("dur") and cur >= st["dur"] - 1):
                print("  → 播完了")
                break
            if cur <= last + 0.1:
                print("  → 卡住不动")
                break
            last = cur
    finally:
        try:
            proc.terminate()
        except Exception:
            pass

    print("\n等服务端记账（8 秒）…")
    time.sleep(8)
    cards = s.api.get_cards(c["course_id"], c["clazz_id"], str(target["knowledge_id"]), num=0)
    for x in (cards.get("tasks") or []):
        mark = " <<<" if str(x.get("job_id")) == str(target["job_id"]) else ""
        print(f"  {x['task_type']:9} {x['title'][:28]:30} filed={x.get('filed')} "
              f"play={x.get('play_ms')}ms{mark}")
    prog = s.api.get_server_progress(c["course_id"], c["clazz_id"])
    print(f"服务端进度: {prog.get('done')}/{prog.get('total')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

