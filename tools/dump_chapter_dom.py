# -*- coding: utf-8 -*-
"""dump 章节页的 iframe/video 结构（定位「媒体数为 0」）。

    python tools/dump_chapter_dom.py <课程名关键字>
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--autoplay-policy=no-user-gesture-required --no-sandbox --disable-gpu "
    "--disable-background-timer-throttling --disable-renderer-backgrounding",
)

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from PySide6.QtCore import QUrl, QTimer  # noqa: E402
from PySide6.QtNetwork import QNetworkCookie  # noqa: E402
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile  # noqa: E402
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.browser.page_runner import chapter_url  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

DUMP = r"""
(function(){
  function info(f, depth){
    var out = {src: String(f.src||'').slice(0,120), hasDoc: false, videos: 0, bodyLen: 0};
    try {
      var d = f.contentDocument;
      if (d) {
        out.hasDoc = true;
        out.videos = d.querySelectorAll('video, audio').length;
        out.bodyLen = d.body ? d.body.innerText.length : 0;
      }
    } catch(e) { out.err = String(e).slice(0,60); }
    return out;
  }
  var frames = Array.from(document.querySelectorAll('iframe')).map(function(f){return info(f,0);});
  return JSON.stringify({
    url: location.href,
    bodyLen: document.body ? document.body.innerText.length : 0,
    videos: document.querySelectorAll('video').length,
    frames: frames,
    text: (document.body ? document.body.innerText : '').slice(0,200)
  });
})()
"""


def main() -> int:
    keyword = sys.argv[1] if len(sys.argv) > 1 else ""
    acc = AccountRepo.list_all()[0]
    session = AccountSession(acc)
    courses = CourseRepo.list_for_account(acc["id"])
    matched = [c for c in courses if keyword and keyword in c["name"]]
    if not matched:
        print("no course", keyword)
        return 1
    course = matched[0]
    tasks = TaskRepo.list_for_course(course["id"])
    video_tasks = [t for t in tasks if t["task_type"] == "video"]
    print(f"course={course['name']} tasks={len(tasks)} video={len(video_tasks)}")
    if not video_tasks:
        return 1
    task = video_tasks[0]
    enc = session.api.get_chapter_enc(course["course_id"], course["clazz_id"],
                                      task["knowledge_id"] or "")
    url = chapter_url(course, task, enc)
    print("task:", task["title"], "url:", url[:150])

    app = QApplication([])
    profile = QWebEngineProfile("domdump", app)
    store = profile.cookieStore()
    for name, value in session.cookies().items():
        c = QNetworkCookie(str(name).encode(), str(value).encode())
        c.setDomain(".chaoxing.com")
        c.setPath("/")
        store.setCookie(c)

    page = QWebEnginePage(profile, app)
    view = QWebEngineView()
    view.setPage(page)
    view.resize(1280, 860)
    view.show()

    state = {"n": 0}

    def dump() -> None:
        state["n"] += 1
        page.runJavaScript(DUMP, 0, show)

    def show(r) -> None:
        print(f"\n--- dump #{state['n']} ---")
        print(str(r)[:1200])
        if state["n"] < 5:
            QTimer.singleShot(6000, dump)
        else:
            app.quit()

    page.loadFinished.connect(lambda ok: (print("loadFinished", ok),
                                          QTimer.singleShot(4000, dump)))
    page.load(QUrl(url))
    QTimer.singleShot(70000, app.quit)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
