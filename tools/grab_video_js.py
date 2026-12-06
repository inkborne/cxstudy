# -*- coding: utf-8 -*-
"""下载视频播放器模块（ananas/modules/video/），找 multimedia/log 的签名实现。"""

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

BASE = "https://mooc1.chaoxing.com/ananas/modules/video/index-video-pc.html"
OUT = ROOT / "_video"
KEYS = ("multimedia/log", "multimedia", "attDurationEnc", "videoFaceCaptureEnc",
        "dytime", "isdrag", "getEnc")


def main() -> int:
    acc = AccountRepo.list_all()[-1]
    session = AccountSession(acc)
    http = session.client

    r = http.get(BASE, headers={"Referer": "https://mooc1.chaoxing.com/"})
    html = r.text or ""
    print(f"{BASE}\n  -> {len(html)} 字节，状态 {r.status}")
    if len(html) < 200:
        print(html[:300])
        return 1

    OUT.mkdir(exist_ok=True)
    (OUT / "index.html").write_text(html, encoding="utf-8", errors="ignore")

    urls = []
    for m in re.finditer(r'(?:src|href)=["\']([^"\']+\.js[^"\']*)["\']', html, re.I):
        urls.append(urljoin(BASE, m.group(1)))
    for m in re.finditer(r'["\']([^"\']*?modules/video/[^"\']*?\.js)["\']', html):
        urls.append(urljoin(BASE, m.group(1)))
    uniq = list(dict.fromkeys(u for u in urls if u.startswith("http")))
    print(f"引用脚本 {len(uniq)} 个")

    joined = html
    for u in uniq:
        try:
            rr = http.get(u, headers={"Referer": BASE})
            body = rr.text or ""
        except Exception as exc:
            print(f"  ! {u[-60:]} {str(exc)[:50]}")
            continue
        if len(body) < 100:
            continue
        name = (u.split("/")[-1].split("?")[0] or "x.js")[:64]
        (OUT / name).write_text(body, encoding="utf-8", errors="ignore")
        joined += "\n" + body
        found = [k for k in KEYS if k in body]
        print(f"  {'★' if found else ' '} {name:46} {len(body):>8}B  {', '.join(found)}")

    (OUT / "all.js").write_text(joined, encoding="utf-8", errors="ignore")
    print(f"\n=== 汇总命中 ===")
    for k in KEYS:
        n = joined.count(k)
        if n:
            print(f"  {k}: {n}")

    m = re.search(r".{300}attDurationEnc.{500}", joined, re.S)
    if m:
        print("\n--- attDurationEnc 附近 ---")
        print(m.group(0)[:800])
    print(f"\n已存到 {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
