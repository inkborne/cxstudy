# -*- coding: utf-8 -*-
"""拉播放器壳页面，看它到底加载了哪些 JS/HTML。"""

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

URLS = [
    "https://mooc1.chaoxing.com/ananas/modules/video/index.html",
    "https://mooc1.chaoxing.com/ananas/modules/video/index-video-pc.html",
    "https://mooc1.chaoxing.com/ananas/modules/video/index.html?v=2026-1030-1154",
]

PAT = re.compile(r"""["']([^"']*?(?:\.js|\.html|\.json)(?:\?[^"']*)?)["']""")


def main() -> int:
    s = AccountSession(AccountRepo.list_all()[-1])
    for u in URLS:
        r = s.client.get(u, headers={"Referer": "https://mooc1.chaoxing.com/"})
        t = r.text or ""
        print(f"\n== {u}  -> {len(t)}B status={r.status}")
        if len(t) < 50:
            continue
        refs = []
        for m in PAT.finditer(t):
            v = m.group(1)
            if v not in refs:
                refs.append(v)
        for v in refs[:40]:
            print("   ", v[:120])
        if not refs:
            print("    (no refs) 前 400 字：")
            print(t[:400])
    return 0


if __name__ == "__main__":
    sys.exit(main())
