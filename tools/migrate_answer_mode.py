# -*- coding: utf-8 -*-
"""把旧的 ``answer.mode`` 迁移为三个答题来源开关。

新版本不再用逗号顺序控制答题，而是：
``answer.use_local`` / ``answer.use_online`` / ``answer.use_ai``。
本脚本按旧 ``answer.mode`` 中出现过的来源写入对应开关。

    python tools/migrate_answer_mode.py          # 只显示将要改什么
    python tools/migrate_answer_mode.py --apply  # 真正写入
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.core.repo import ConfigRepo  # noqa: E402

def main() -> int:
    apply = "--apply" in sys.argv
    cur = ConfigRepo.get("answer.mode", "") or ""
    modes = {x.strip().lower() for x in cur.split(",") if x.strip()}
    targets = {
        "answer.use_local": "1" if "local" in modes else "0",
        "answer.use_online": "1" if "online" in modes else "0",
        "answer.use_ai": "1" if "ai" in modes else "0",
    }
    if not any(v == "1" for v in targets.values()):
        # 空配置或旧 page-only 配置默认启用免费来源，避免无来源可用。
        targets["answer.use_local"] = "1"
        targets["answer.use_online"] = "1"
        targets["answer.use_ai"] = "1"

    print(f"数据库: {paths.DB_PATH}")
    print(f"当前 answer.mode = {cur!r}")
    print(f"→ 开关配置: {targets}")
    if not apply:
        print("（这是预览。加 --apply 才真正写入）")
        return 0
    ConfigRepo.set_many(targets)
    print("✅ 已写入答题来源开关")
    return 0


if __name__ == "__main__":
    sys.exit(main())
