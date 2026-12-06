# -*- coding: utf-8 -*-
"""从 cards.html 里提取播放器脚本并下载，找 uParse（播放器入口）与签名逻辑。"""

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

from app.core.repo import AccountRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

CARDS = ROOT / "_cards"
OUT = ROOT / "_player"
BASE = "https://mooc1.chaoxing.com/mooc-ans/knowledge/cards"
KEYS = ("uParse", "reportUrl", "multimedia", "attDurationEnc", "dytime", "isdrag")


def main() -> int:
    html_path = CARDS / "cards.html"
    if not html_path.exists():
        print("先跑 tools/grab_cards.py")
        return 1
    html = html_path.read_text(encoding="utf-8", errors="ignore")

    urls = []
    for m in re.finditer(r'<script[^>]+src=["\']([^"\']+)["\']', html, re.I):
        urls.append(urljoin(BASE, m.group(1)))
    seen, uniq = set(), []
    for u in urls:
        if u not in seen:
            seen.add(u)
            uniq.append(u)
    print(f"cards 引用 {len(uniq)} 个脚本：")
    for u in uniq:
        print("  ", u)

    acc = AccountRepo.list_all()[-1]
    session = AccountSession(acc)
    http = session.client

    OUT.mkdir(exist_ok=True)
    hits = []
    for u in uniq:
        try:
            r = http.get(u, headers={"Referer": BASE})
            body = r.text or ""
        except Exception as exc:
            print(f"  ! {u[-50:]} {str(exc)[:50]}")
            continue
        if len(body) < 100:
            continue
        name = (u.split("/")[-1].split("?")[0] or "x.js")[:60]
        (OUT / name).write_text(body, encoding="utf-8", errors="ignore")
        found = [k for k in KEYS if k in body]
        mark = "★" if found else " "
        print(f"  {mark} {name:44} {len(body):>8}B  {', '.join(found)}")
        if found:
            hits.append((name, found))

    print(f"\n命中 {len(hits)} 个 -> {OUT}")
    # 直接在命中的文件里定位 uParse 定义
    for name, found in hits:
        if "uParse" not in found:
            continue
        text = (OUT / name).read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"uParse\s*=\s*function|function\s+uParse", text)
        if m:
            start = max(0, m.start() - 200)
            print(f"\n=== {name} 里的 uParse（offset {m.start()}）===")
            print(text[start:start + 600])
    return 0


if __name__ == "__main__":
    sys.exit(main())
