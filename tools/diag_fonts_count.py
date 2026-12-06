# -*- coding: utf-8 -*-
"""数一下作业页里到底有几份 @font-face，各自覆盖多少码位。"""

from __future__ import annotations

import base64
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402
from app.engines.fontdecode import build_map, decode  # noqa: E402
from app.engines.quiz import QuizSolver  # noqa: E402


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]
    qs = [t for t in TaskRepo.list_for_course(c["id"]) if t["task_type"] == "quiz"]
    t = qs[0]
    solver = QuizSolver(s, a["id"])
    entry = solver._entry_from_browser(c, t)
    page = solver._fetch_work_page(c, t, entry)
    print(f"作业页 {len(page)} 字节")

    faces = re.findall(r"@font-face\s*\{[^}]*?base64,([A-Za-z0-9+/=]+)", page)
    print(f"@font-face 数量: {len(faces)}")
    names = re.findall(r"font-family:\s*['\"]?([\w-]+)['\"]?", page)
    print("font-family:", sorted(set(names)))

    all_map: dict[str, str] = {}
    for i, b64 in enumerate(faces):
        data = base64.b64decode(b64 + "=" * (-len(b64) % 4))
        m = build_map(data, account_id=a["id"])
        print(f"  字体{i}: {len(data)} 字节 -> {len(m)} 条映射")
        all_map.update(m)

    print(f"\n合并映射 {len(all_map)} 条")
    for raw in ("创新呈少款人的事，大多款人不需要创新",
                "创新思雄呈可以培养的",
                "下面岴岹岺新岶岵述中，岻岷个是正确岶?"):
        print(f"  原文: {raw}")
        print(f"  还原: {decode(raw, all_map)}")

    # 看这些乱码字的码位在不在映射里
    for ch in "呈款雄肉亭":
        code = ord(ch)
        print(f"  {ch} U+{code:04X} 在映射里: {ch in all_map}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
