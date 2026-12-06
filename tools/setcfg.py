# -*- coding: utf-8 -*-
"""设置 config 键（避免 PowerShell here-string 的转义坑）。

    set CX_DATA_DIR=<data>
    python tools/setcfg.py browser.enable_player 0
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
    if len(sys.argv) < 3:
        for k, v in sorted(ConfigRepo.load_all().items()):
            print(f"{k} = {v}")
        return 0
    ConfigRepo.set(sys.argv[1], sys.argv[2])
    print(f"{sys.argv[1]} = {ConfigRepo.get(sys.argv[1])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
