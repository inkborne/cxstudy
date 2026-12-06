# -*- coding: utf-8 -*-
"""验证：读 iframe 的重定向后地址，能否拿到真实 workId 并成功拉取作业页。

针对「2.2测试更新」——用户手动能进、程序 403 的那个。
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

JOB = "f29e584e3b624efcb999ff75df17005d"


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]
    t = [x for x in TaskRepo.list_for_course(c["id"]) if JOB in str((x.get("extra") or {}).get("workid"))][0]
    print(f"目标作业: {t['title']}  kid={t['knowledge_id']}")

    kid = str(t["knowledge_id"])
    enc = s.api.get_chapter_enc(c["course_id"], c["clazz_id"], kid)
    url = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
           f"chapterId={kid}&courseId={c['course_id']}&clazzid={c['clazz_id']}"
           f"&cpi=509090398&enc={enc}&mooc2=1")

    port = random.randint(9600, 9699)
    prof = tempfile.mkdtemp(prefix="cxru_")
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
        time.sleep(18)

        # 点开目标作业
        click = r"""
(function(){
  const wantJob = %JOB%;
  let hit = '';
  function go(doc, depth) {
    if (depth > 5 || hit) return;
    let fs = [];
    try { fs = doc.querySelectorAll('iframe.ans-work-module, iframe[module="work"]'); } catch (e) {}
    for (const f of fs) {
      const d = f.getAttribute('data') || '';
      if (d.indexOf(wantJob) < 0) continue;
      try { f.scrollIntoView({block:'center'}); } catch (e) {}
      try { f.click(); } catch (e) {}
      let title = ''; try { title = JSON.parse(d).title || ''; } catch (e) {}
      hit = title; return;
    }
    try {
      for (const f of doc.querySelectorAll('iframe')) {
        let d = null; try { d = f.contentDocument; } catch (e) { continue; }
        if (d) { go(d, depth + 1); if (hit) return; }
      }
    } catch (e) {}
  }
  go(document, 0);
  return hit || 'not found';
})()
""".replace("%JOB%", json.dumps(JOB))
        print("点击:", cdp.evaluate(click))
        time.sleep(10)

        # 列出所有 iframe 的 raw src 与实时地址
        dump = r"""
(function(){
  const out = [];
  function scan(doc, depth) {
    if (depth > 4) return;
    let fs = [];
    try { fs = doc.querySelectorAll('iframe'); } catch (e) { return; }
    for (const f of fs) {
      let live = '';
      try { live = f.contentWindow.location.href || ''; } catch (e) { live = '(cross-origin)'; }
      const raw = f.getAttribute('src') || '';
      if ((raw + live).indexOf('work') >= 0 ||
          (raw + live).indexOf('doHomeWork') >= 0) {
        out.push({raw: raw.slice(0, 130), live: live.slice(0, 220)});
      }
      try { const d = f.contentDocument; if (d) scan(d, depth + 1); } catch (e) {}
    }
  }
  scan(document, 0);
  return JSON.stringify(out);
})()
"""
        data = json.loads(cdp.evaluate(dump) or "[]")
        print(f"\n找到 {len(data)} 个作业相关 iframe:")
        target_url = ""
        for i, item in enumerate(data):
            print(f"  [{i}] raw ={item['raw']}")
            print(f"      live={item['live']}")
            if JOB in (item["raw"] + item["live"]) and item["live"].startswith("http"):
                target_url = item["live"]
            elif not target_url and item["live"].startswith("http") and "doHomeWorkNew" in item["live"]:
                target_url = item["live"]

        print(f"\n选中的实时 URL:\n  {target_url[:250]}")
        ids = {}
        for key in ("workId", "workAnswerId", "enc", "ktoken"):
            m = re.search(rf"[?&]{key}=([^&]+)", target_url)
            if m:
                ids[key] = m.group(1)
        print(f"  参数: {ids}")

        if ids.get("workId"):
            # 直接请求这个实时 URL
            r = s.client.get(target_url,
                             headers={"Referer": "https://mooc1.chaoxing.com/ananas/modules/work/index.html"})
            body = r.text or ""
            n_block = len(re.findall(r'class="singleQuesId"', body))
            n_ans = len(set(re.findall(r'name="answer(\d+)"', body)))
            st = re.search(r"stuStatus[^>]{0,40}?value=[\"']?(\d+)", body)
            print(f"\n直连结果: HTTP {r.status}  {len(body)} 字节  "
                  f"题块={n_block} answer域={n_ans} stuStatus={st.group(1) if st else '?'}")
            if n_block == 0:
                txt = re.sub(r"<[^>]+>", " ", body)
                print("  正文:", re.sub(r"\s+", " ", txt)[:200])
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
