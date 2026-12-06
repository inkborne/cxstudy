# -*- coding: utf-8 -*-
"""拉 knowledge/cards 的原始 HTML，从内联 <script> 里找上报/签名逻辑。

播放器页面是 cards 接口返回的一大段 HTML（含 mArg 和内联脚本），
multimedia/log 的拼装就在这些内联脚本里——不在独立 .js 文件中。

    set CX_DATA_DIR=dist\\data
    python tools/grab_cards.py
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.constants import API  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

OUT = ROOT / "_cards"
KEYS = ("multimedia/log", "multimedia", "dytime", "attDurationEnc", "isdrag",
        "videoFaceCaptureEnc", "enc=")


def main() -> int:
    acc = AccountRepo.list_all()[-1]
    session = AccountSession(acc)
    courses = [c for c in CourseRepo.list_for_account(acc["id"]) if "可编程" in c["name"]]
    course = courses[0]
    tasks = [t for t in TaskRepo.list_for_course(course["id"]) if t["task_type"] == "video"]
    task = tasks[0]

    params = {
        "clazzid": course["clazz_id"],
        "courseid": course["course_id"],
        "knowledgeid": task["knowledge_id"],
        "num": "0",
        "ut": "s",
        "cpi": course.get("cpi") or "",
        "v": "2024-1212-1403",
        "mooc2": "1",
        "isMicroCourse": "false",
        "editorPreview": "0",
    }
    url = "https://mooc1.chaoxing.com/mooc-ans/knowledge/cards"
    ref = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
           f"chapterId={task['knowledge_id']}&courseId={course['course_id']}"
           f"&clazzid={course['clazz_id']}&cpi={course.get('cpi') or ''}&mooc2=1")
    r = session.client.get(url, params=params, headers={"Referer": ref})
    html = r.text or ""
    print(f"cards HTML {len(html)} 字节，状态 {r.status}")
    if len(html) < 500:
        print(html[:400])
        return 1

    OUT.mkdir(exist_ok=True)
    (OUT / "cards.html").write_text(html, encoding="utf-8", errors="ignore")

    # 抽出所有内联 script
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S | re.I)
    print(f"内联脚本 {len(scripts)} 段")
    joined = "\n".join(scripts)
    (OUT / "inline.js").write_text(joined, encoding="utf-8", errors="ignore")

    print("\n=== 关键字命中 ===")
    for k in KEYS:
        n = joined.count(k)
        if n:
            print(f"  {k}: {n} 次")

    # 把含 multimedia 的片段打出来
    for m in re.finditer(r".{200}multimedia.{400}", joined, re.S):
        print("\n--- 片段 ---")
        print(m.group(0)[:700])
        break

    # 找 enc 相关函数定义
    for m in re.finditer(r"function\s+(\w*[Ee]nc\w*)\s*\(", joined):
        print("函数:", m.group(1))

    print(f"\n原始 HTML / 内联脚本已存到 {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
