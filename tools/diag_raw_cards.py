# -*- coding: utf-8 -*-
"""直接打 get_cards 的原始响应，看服务端到底用什么字段标记「已完成」。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.core.repo import AccountRepo, CourseRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


def main() -> int:
    kid = sys.argv[1] if len(sys.argv) > 1 else "1236000560"
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]

    import re

    from app.constants import MOOC1  # noqa: E402

    url = f"{MOOC1}/mooc-ans/knowledge/cards"
    params = {
        "clazzid": c["clazz_id"], "courseid": c["course_id"], "knowledgeid": kid,
        "num": "0", "ut": "s", "cpi": "", "v": "2025-0424-1038-3",
        "mooc2": "1", "isMicroCourse": "false", "editorPreview": "0",
    }
    r = s.client.get(url, params=params)
    print(f"HTTP {r.status}  {len(r.text)} 字节\n")

    text = r.text
    m = re.search(r"mArg\s*=\s*(\{.*?\});", text, re.S)
    if not m:
        m = re.search(r"window\.mArg\s*=\s*(\{.*\})", text, re.S)
    if m:
        data = json.loads(m.group(1))
    else:
        # 退回：找 attachments 数组
        m2 = re.search(r'"attachments"\s*:\s*(\[.*?\])\s*,\s*"defaults"', text, re.S)
        if not m2:
            print("没解析到 mArg/attachments，前 400 字符：")
            print(text[:400])
            return 1
        data = {"attachments": json.loads(m2.group(1))}

    atts = data.get("attachments") or []
    print(f"attachments: {len(atts)}")
    for i, att in enumerate(atts):
        if not isinstance(att, dict):
            continue
        prop = att.get("property") or {}
        if isinstance(prop, str):
            try:
                prop = json.loads(prop)
            except ValueError:
                prop = {}
        print(f"\n--- att{i} module={prop.get('module')} ---")
        print("  顶层字段:", sorted(att.keys()))
        # 所有像「状态」的值
        interesting = {k: v for k, v in att.items()
                       if isinstance(v, (int, bool, str)) and len(str(v)) < 20
                       and any(t in k.lower() for t in
                               ("filed", "finish", "status", "pass", "done", "complete", "job"))}
        print("  状态类字段:", json.dumps(interesting, ensure_ascii=False))
        pinfo = {k: prop.get(k) for k in ("module", "jobid", "objectid", "name", "title",
                                          "isFiled", "jobFinish", "status", "isPassed")
                 if prop.get(k) is not None}
        print("  property 关键:", json.dumps(pinfo, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

