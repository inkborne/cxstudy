# -*- coding: utf-8 -*-
"""直接从学习通页面里扒出所有 JS 文件，下载后搜签名算法。

不用抓包：章节页 HTML 里就列着播放器要加载的脚本，
把它们的 URL 全取出来批量下载，再 grep ``enc`` / ``sign`` / ``multimedia``。

    set CX_DATA_DIR=dist\\data
    python tools/grab_js.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import urljoin

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

OUT = ROOT / "_js"
KEYS = ("multimedia/log", "getEnc", "dytime", "attDurationEnc", "isdrag",
        "videoFaceCaptureEnc", "Enc(", "sign")


def extract_scripts(html: str, base: str) -> list[str]:
    urls = []
    for m in re.finditer(r'<script[^>]+src=["\']([^"\']+)["\']', html, re.I):
        urls.append(urljoin(base, m.group(1)))
    for m in re.finditer(r'["\']([^"\']*?\.js(?:\?[^"\']*)?)["\']', html):
        u = m.group(1)
        if u.startswith("//") or u.startswith("http") or u.startswith("/"):
            urls.append(urljoin(base, u))
    seen, out = set(), []
    for u in urls:
        if u in seen or not u.startswith("http"):
            continue
        seen.add(u)
        out.append(u)
    return out


def main() -> int:
    acc = AccountRepo.list_all()[-1]
    session = AccountSession(acc)
    courses = [c for c in CourseRepo.list_for_account(acc["id"]) if "可编程" in c["name"]]
    course = courses[0]
    tasks = [t for t in TaskRepo.list_for_course(course["id"]) if t["task_type"] == "video"]
    task = tasks[0]
    enc = session.api.get_chapter_enc(course["course_id"], course["clazz_id"],
                                      task["knowledge_id"] or "")
    page_url = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
                f"chapterId={task['knowledge_id']}&courseId={course['course_id']}"
                f"&clazzid={course['clazz_id']}&cpi={course.get('cpi') or ''}"
                f"&enc={enc}&mooc2=1")
    print("章节页:", page_url[:110])

    http = session.client
    resp = http.get(page_url, headers={"Referer": "https://mooc1.chaoxing.com/"})
    html = resp.text
    print(f"页面 {len(html)} 字节，状态 {resp.status}")

    urls = extract_scripts(html, page_url)

    # cards 页面里还有一层（播放器就挂在那里）
    m = re.search(r'(/mooc-ans/knowledge/cards\?[^"\'<> ]+)', html)
    if m:
        cards_url = urljoin(page_url, m.group(1).replace("&amp;", "&"))
        try:
            r2 = http.get(cards_url, headers={"Referer": page_url})
            print(f"cards {len(r2.text)} 字节")
            urls += extract_scripts(r2.text, cards_url)
        except Exception as exc:
            print("cards 拉取失败:", exc)

    seen, uniq = set(), []
    for u in urls:
        if u not in seen:
            seen.add(u)
            uniq.append(u)
    print(f"\n发现 {len(uniq)} 个 JS/资源链接")

    OUT.mkdir(exist_ok=True)
    hits: list[tuple[str, str, int]] = []
    for i, u in enumerate(uniq):
        if ".js" not in u:
            continue
        try:
            r = http.get(u, headers={"Referer": page_url})
        except Exception as exc:
            print(f"  ! {u[-60:]} 下载失败 {exc}")
            continue
        body = r.text
        if len(body) < 200:
            continue
        name = re.sub(r"[^\w.-]", "_", u.split("/")[-1])[:60] or f"js{i}.js"
        (OUT / name).write_text(body, encoding="utf-8", errors="ignore")
        found = [k for k in KEYS if k in body]
        if found:
            hits.append((u, name, len(body)))
            print(f"  ★ {name} ({len(body)}B) 命中: {', '.join(found)}")
        else:
            print(f"    {name} ({len(body)}B)")

    print(f"\n=== 相关文件 {len(hits)} 个 ===")
    for u, name, size in hits:
        print(f"  {name}  {u}")
    print(f"\n全部已存到 {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())


