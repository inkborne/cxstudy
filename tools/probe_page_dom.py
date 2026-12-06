# -*- coding: utf-8 -*-
"""用真实的 QtWebEngine 打开章节页，把渲染后的 DOM 结构 dump 出来。

目的：确认任务点（objectid / jobid / module / duration）在页面渲染后才出现，
从而决定「页面发现 + API 完成」的混合方案。

    python tools/probe_page_dom.py [node_index]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from PySide6.QtCore import QUrl, QTimer  # noqa: E402
from PySide6.QtNetwork import QNetworkCookie  # noqa: E402
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.constants import MOOC1  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

DUMP_JS = r"""
(function(){
  function attrs(el){
    return {
      tag: el.tagName,
      id: el.id || null,
      cls: el.className || null,
      src: el.src || null,
      objectid: el.getAttribute('objectid'),
      jobid: el.getAttribute('jobid'),
      mid: el.getAttribute('mid'),
      module: el.getAttribute('module'),
      data: (el.getAttribute('data')||'').slice(0,300)
    };
  }
  return JSON.stringify({
    url: location.href,
    bodyLen: document.body ? document.body.innerHTML.length : 0,
    iframes: Array.from(document.querySelectorAll('iframe')).map(attrs),
    videos: Array.from(document.querySelectorAll('video')).map(function(v){
      return {src: v.src, duration: v.duration, currentTime: v.currentTime};
    }),
    cards: Array.from(document.querySelectorAll('[cardid]')).map(function(e){
      return {cardid: e.getAttribute('cardid'), text: (e.innerText||'').slice(0,40)};
    }),
    jobIcons: Array.from(document.querySelectorAll('.ans-job-icon, .ans-attach-online')).map(function(e){
      return {cls: e.className, title: e.title||null};
    })
  });
})()
"""


def main() -> int:
    node_index = int(sys.argv[1]) if len(sys.argv) > 1 else 1

    acc = AccountRepo.list_all()[0]
    course = CourseRepo.list_for_account(acc["id"])[0]
    session = AccountSession(acc)
    api = session.api
    cid, clazz, cpi = course["course_id"], course["clazz_id"], course.get("cpi") or ""
    nodes = api.get_chapter_tree(cid, clazz, cpi)
    node = nodes[node_index]
    kid = node["knowledge_id"]
    print(f"target: idx={node['idx']} kid={kid} {node['name'][:44]}")

    # 关键：studentstudy 不带 enc 会返回空白壳页面，enc 要从 cards 页面的 var _from 里取
    import re as _re

    from app.constants import API as _API

    first = api.client.get(_API["knowledge_cards"], params={
        "clazzid": clazz, "courseid": cid, "knowledgeid": kid, "num": node["idx"],
        "ut": "s", "cpi": cpi, "isPhone": "0", "control": "true",
    })
    m = _re.search(r"var\s+_from\s*=\s*'([^']+)'", first.text or "")
    enc = m.group(1).split("_")[-1] if m else ""
    print("enc:", enc)

    app = QApplication([])
    profile = QWebEngineProfile("domprobe", app)
    store = profile.cookieStore()
    for name, value in session.cookies().items():
        c = QNetworkCookie(str(name).encode(), str(value).encode())
        c.setDomain(".chaoxing.com")
        c.setPath("/")
        store.setCookie(c)

    page = QWebEnginePage(profile, app)
    url = QUrl(f"{MOOC1}/mycourse/studentstudy?chapterId={kid}&courseId={cid}"
               f"&clazzid={clazz}&cpi={cpi}&enc={enc}&mooc2=1")
    print("loading", url.toString())

    state = {"tries": 0}

    def poll():
        state["tries"] += 1
        page.runJavaScript(DUMP_JS, 0, on_result)

    def on_result(result):
        try:
            data = json.loads(result) if result else {}
        except ValueError:
            data = {"raw": str(result)[:300]}
        iframes = data.get("iframes") or []
        videos = data.get("videos") or []
        print(f"\n--- poll #{state['tries']} url={data.get('url')} bodyLen={data.get('bodyLen')} "
              f"iframes={len(iframes)} videos={len(videos)}")
        for f in iframes:
            print("  iframe:", json.dumps({k: v for k, v in f.items() if v}, ensure_ascii=False)[:300])
        for v in videos:
            print("  video:", json.dumps(v, ensure_ascii=False)[:200])
        for c in (data.get("cards") or [])[:6]:
            print("  card:", json.dumps(c, ensure_ascii=False)[:120])
        for j in (data.get("jobIcons") or [])[:6]:
            print("  jobIcon:", json.dumps(j, ensure_ascii=False)[:160])

        if state["tries"] < 6:
            QTimer.singleShot(2500, poll)
        else:
            app.quit()

    page.loadFinished.connect(lambda ok: (print("loadFinished", ok),
                                          QTimer.singleShot(3000, poll)))
    page.load(url)
    QTimer.singleShot(30000, app.quit)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
