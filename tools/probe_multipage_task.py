# -*- coding: utf-8 -*-
"""检查 insertimage/多页课件的 iframe、标签和翻页按钮。"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.browser.cdp_runner import CdpPlaybackRunner  # noqa: E402
from app.browser.page_runner import chapter_url  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

SCAN = r"""
(function(){
  const roots = [];
  const seen = new Set();
  function scan(doc, hint, depth) {
    if (!doc || depth > 10 || seen.has(doc)) return;
    seen.add(doc);
    const item = {
      depth: depth,
      hint: String(hint || '').slice(0, 180),
      url: String(doc.location && doc.location.href || '').slice(0, 240),
      title: String(doc.title || '').slice(0, 120),
      nodes: 0,
      text: '',
      buttons: [],
      tabs: [],
      iframes: [],
      tabHtml: ''
    };
    try { item.nodes = doc.querySelectorAll('*').length; } catch (e) {}
    try { item.text = String((doc.body && doc.body.innerText) || '').replace(/\s+/g,' ').slice(0,1600); } catch (e) {}
    try {
      doc.querySelectorAll('button, a, [role=button], input[type=button], .btn, .button, span, div').forEach(el => {
        const t = String((el.innerText || el.value || el.getAttribute('title') || '') || '').trim().slice(0,40);
        if (!t) return;
        if (/下一页|上一页|完成|已看|标记|继续|确定|保存|提交|教学|微课|设计|讲解|作业/.test(t)) {
          const r = el.getBoundingClientRect();
          item.buttons.push({
            tag: el.tagName, text: t,
            id: String(el.id || '').slice(0,80),
            cls: String(el.className || '').slice(0,120),
            x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height)
          });
        }
      });
    } catch (e) {}
    try {
      doc.querySelectorAll('[class*=tab],[class*=Tab],[class*=page],[class*=Page],[id*=tab],[id*=page]').forEach(el => {
        const r = el.getBoundingClientRect();
        if (r.width < 2 || r.height < 2) return;
        item.tabs.push({
          tag: el.tagName, text: String(el.innerText || '').replace(/\s+/g,' ').slice(0,80),
          id: String(el.id || '').slice(0,80), cls: String(el.className || '').slice(0,120),
          x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height)
        });
      });
    } catch (e) {}
    try {
      const tab = doc.getElementById('prev_tab');
      if (tab) item.tabHtml = String(tab.outerHTML || '').slice(0, 12000);
    } catch (e) {}
    try {
      doc.querySelectorAll('iframe').forEach(f => {
        const src = String(f.getAttribute('src') || '').slice(0,220);
        const data = String(f.getAttribute('data') || '').slice(0,120);
        item.iframes.push({src:src,data:data});
        let child = null;
        try { child = f.contentDocument; } catch (e) {}
        if (child) scan(child, data || hint, depth + 1);
      });
    } catch (e) {}
    roots.push(item);
  }
  scan(document, '', 0);
  return JSON.stringify(roots);
})()
"""


def main() -> int:
    task_id = int(sys.argv[1])
    session = AccountSession(AccountRepo.get(3))
    task = TaskRepo.get(task_id)
    course = CourseRepo.get(int(task["course_ref"]))
    enc = session.api.get_chapter_enc(
        course["course_id"], course["clazz_id"], task["knowledge_id"])
    url = chapter_url(course, task, enc)
    runner = CdpPlaybackRunner(session)
    try:
        runner.ensure(url)
        cdp = runner._cdp
        cdp.call("Page.navigate", url=url)
        time.sleep(15)
        cardid = str((task.get("extra") or {}).get("cardid") or "")
        if cardid:
            activate = r"""
(function(){
  const cardid = %CARDID%;
  const li = document.querySelector('#prev_tab .prev_ul li[cardid="' + cardid + '"]');
  if (!li) return JSON.stringify({ok:false, cardid:cardid});
  li.click();
  return JSON.stringify({ok:true, cardid:cardid, text:(li.innerText||'').trim()});
})()
"""
            print("activate", cdp.evaluate(
                activate.replace("%CARDID%", json.dumps(cardid))), flush=True)
            time.sleep(6)
        print(json.dumps(json.loads(cdp.evaluate(SCAN) or "[]"),
                         ensure_ascii=False, indent=2))
    finally:
        runner.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
