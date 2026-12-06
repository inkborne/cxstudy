# -*- coding: utf-8 -*-
"""下载真正的播放器 JS（index.js / videojs-ext）并定位 enc 生成逻辑。"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core import db  # noqa: E402

db.init_db()

from app.core.repo import AccountRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

BASE = "https://mooc1.chaoxing.com"
FILES = [
    "/ananas/modules/video/index.js?v=2026-1027-001",
    "/ananas/videojs-ext/videojs-ext.min.js?v=2026-1030-1753",
    "/ananas/modules/video/aplus_queue.js?v=2025-0416-1714",
    "/ananas/modules/video/watermark.js?v=2024-0222-1155",
    "/ananas/modules/video/form.utils.js",
]
OUT = ROOT / "_player2"
KEYS = ("multimedia/log", "multimedia", "attDurationEnc", "videoFaceCaptureEnc",
        "dytime", "isdrag", "enc=", "md5", "getEnc")


def main() -> int:
    s = AccountSession(AccountRepo.list_all()[-1])
    OUT.mkdir(exist_ok=True)
    hits = []
    for f in FILES:
        u = BASE + f
        r = s.client.get(u, headers={"Referer": BASE + "/ananas/modules/video/index.html"})
        body = r.text or ""
        name = f.split("/")[-1].split("?")[0]
        print(f"{name:28} {len(body):>9}B status={r.status}")
        if len(body) < 100:
            continue
        (OUT / name).write_text(body, encoding="utf-8", errors="ignore")
        found = [k for k in KEYS if k in body]
        if found:
            hits.append((name, found))
            print(f"   ★ 命中: {', '.join(found)}")

    print("\n=== 在命中的文件里定位 enc 计算 ===")
    for name, found in hits:
        text = (OUT / name).read_text(encoding="utf-8", errors="ignore")
        # 找 xxxEnc = md5(...) / enc = ... 之类
        pats = [
            r".{160}attDurationEnc.{240}",
            r".{160}videoFaceCaptureEnc.{240}",
            r"enc\s*[:=]\s*[^;]{0,200}",
            r".{100}multimedia/log.{160}",
        ]
        for p in pats:
            for m in re.finditer(p, text, re.S):
                snippet = m.group(0).replace("\n", " ")
                print(f"\n--- {name} ---")
                print(snippet[:520])
                break
    print(f"\n已存到 {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
