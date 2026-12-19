# -*- coding: utf-8 -*-
"""对比「已完成的 PPT」和「未完成的 PPT」在服务端字段上的差别。"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.constants import MOOC1  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

# 已知：1.2 / 1.3 的 PPT 服务端显示已完成；2.1 的 3 个 PPT 未完成
CASES = [
    ("1238162908", "1.2 PLC的产生和结构组成（已完成）"),
    ("1238162911", "1.3 PLC的分类（已完成）"),
    ("1238162858", "2.1 任务1（未完成）"),
]


def dump_att(course: AccountSession, s, kid: str, label: str) -> None:  # noqa: ANN001
    pass


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"] and x["total_points"] == 113][0]

    for kid, label in CASES:
        url = f"{MOOC1}/mooc-ans/knowledge/cards"
        params = {
            "clazzid": c["clazz_id"], "courseid": c["course_id"],
            "knowledgeid": kid, "num": "0", "ut": "s", "cpi": "509090398",
            "v": "2025-0424-1038-3", "mooc2": "1",
            "isMicroCourse": "false", "editorPreview": "0",
        }
        r = s.client.get(url, params=params)
        h = r.text
        m = re.search(r"mArg\s*=\s*(\{.*?\});", h, re.S)
        if not m:
            print(f"=== {label} === 解析失败\n")
            continue
        data = json.loads(m.group(1))
        atts = data.get("attachments") or []
        print(f"=== {label}  kid={kid}  附件 {len(atts)} 个 ===")
        for att in atts:
            if not isinstance(att, dict):
                continue
            prop = att.get("property") or {}
            if isinstance(prop, str):
                try:
                    prop = json.loads(prop)
                except ValueError:
                    prop = {}
            mod = str(prop.get("module") or "")
            if "doc" not in mod.lower():
                continue
            name = str(prop.get("name") or prop.get("title") or "")[:36]
            print(f"  module={mod}  name={name}")
            keys = [k for k in att.keys() if k != "property"]
            print(f"    顶层字段: {sorted(keys)}")
            for k in ("isPassed", "jobFinish", "isFiled", "status", "playTime",
                      "attDuration", "readTime", "page", "pagenum", "finishTime"):
                if k in att:
                    print(f"      {k} = {att[k]!r}")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
